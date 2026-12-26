"""Exercise publication with real wheels and an offline GitHub CLI double."""

import json
import tomllib
from pathlib import Path
from typing import cast
from unittest.mock import Mock, call

import publish_release as release
import pytest
from build_wheel import PLUGIN, Nightly, build

BASE = tomllib.loads((PLUGIN / "pyproject.toml").read_text())["project"]["version"]
TAG = f"v{BASE}"
MAIN = "refs/heads/main"
SOURCE = Nightly(142, "abcdef01" * 5)
DAY = "20261226"
STAMP = "2026-12-27T00:15:00+03:00"
NIGHTLY_TAG = f"nightly-{DAY}-{SOURCE.sha[:12]}"


def entry(tag: str, *, prerelease: bool = False) -> release.Release:
    return {
        "tag_name": tag,
        "prerelease": prerelease,
        "draft": False,
        "target_commitish": "main",
        "author": {"login": "github-actions[bot]"},
        "body": "",
        "assets": [],
    }


def published(build: Nightly) -> release.Release:
    item = entry(f"nightly-{DAY}-{build.short_sha}", prerelease=True)
    item["body"] = release.BUILD_MARKER
    item["target_commitish"] = build.sha
    item["assets"] = [
        {
            "name": f"k3d_kalibrators-{build.version(BASE)}-py3-none-any.whl",
            "state": "uploaded",
        },
    ]
    return item


def source_wheel() -> Path:
    return Path(published(SOURCE)["assets"][0]["name"])


def archived(number: int) -> release.Release:
    return published(Nightly(number, f"{number:012x}" + "a" * 28))


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> Mock:
    cli = Mock(spec=release.gh)
    monkeypatch.setattr(release, "gh", cli)
    return cli


@pytest.fixture
def push(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    event = tmp_path / "push.json"
    event.write_text(
        json.dumps(
            {
                "ref": MAIN,
                "deleted": False,
                "after": SOURCE.sha,
                "head_commit": {"timestamp": STAMP},
            },
        ),
    )
    for key, value in {
        "REPOSITORY": release.REPOSITORY,
        "EVENT_NAME": "push",
        "EVENT_PATH": str(event),
        "REF": MAIN,
        "SHA": SOURCE.sha,
        "RUN_NUMBER": str(SOURCE.run_number),
    }.items():
        monkeypatch.setenv(f"GITHUB_{key}", value)
    return tmp_path


@pytest.fixture
def tag_push(push: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    ref = f"refs/tags/{TAG}"
    monkeypatch.setenv("GITHUB_REF", ref)
    (push / "push.json").write_text(json.dumps({"ref": ref, "deleted": False}))
    return build(PLUGIN, push)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("REPOSITORY", "fork/k3d-orca-plugins"),
        ("EVENT_NAME", "pull_request"),
        ("EVENT_NAME", "workflow_dispatch"),
        ("REF", "refs/heads/another"),
        ("SHA", "1" * 40),
    ],
)
def test_untrusted_event_cannot_publish(
    push: Path,
    github: Mock,
    monkeypatch: pytest.MonkeyPatch,
    key: str,
    value: str,
) -> None:
    build(PLUGIN, push, nightly=SOURCE)
    monkeypatch.setenv(f"GITHUB_{key}", value)
    with pytest.raises(ValueError):
        release.publish(push)
    github.assert_not_called()


@pytest.mark.parametrize("ref", [MAIN, "refs/tags/v1.0"])
def test_deleted_ref_cannot_publish(
    push: Path,
    github: Mock,
    monkeypatch: pytest.MonkeyPatch,
    ref: str,
) -> None:
    monkeypatch.setenv("GITHUB_REF", ref)
    (push / "push.json").write_text(json.dumps({"ref": ref, "deleted": True}))
    with pytest.raises(ValueError, match="live push"):
        release.publish(push)
    github.assert_not_called()


def test_main_rejects_an_ordinary_wheel(push: Path, github: Mock) -> None:
    build(PLUGIN, push)
    with pytest.raises(ValueError, match="filename"):
        release.publish(push)
    github.assert_not_called()


def test_tag_drafts_the_verified_wheel_with_notes_since_last_recommendation(
    tag_push: Path,
    github: Mock,
) -> None:
    previous = entry("v0.10-beta")
    draft = entry("v99.0")
    draft["draft"] = True
    github.side_effect = [
        SOURCE.sha,
        json.dumps(
            [
                [draft, entry("v12.0", prerelease=True), archived(3), entry("vNext")],
                [entry("v0.9-beta"), previous],
            ],
        ),
        "created",
    ]
    release.publish(tag_push.parent)
    args = github.call_args.args
    assert args[:4] == ("release", "create", TAG, str(tag_push))
    assert "--verify-tag" in args and "--draft" in args
    assert "--prerelease" not in args and "--latest" not in args
    assert "--generate-notes" in args
    assert args[args.index("--notes-start-tag") + 1] == previous["tag_name"]
    notes = args[args.index("--notes") + 1]
    assert f"/releases/download/{TAG}/{tag_push.name}" in notes
    assert "Install local plugin" in notes


def test_moved_version_tag_cannot_publish(tag_push: Path, github: Mock) -> None:
    github.return_value = "0" * 40
    with pytest.raises(ValueError, match="tested commit"):
        release.publish(tag_push.parent)
    assert github.call_count == 1


@pytest.mark.parametrize("draft", [True, False], ids=["edited-draft", "published"])
def test_tag_retry_preserves_release_and_author_edits(
    tag_push: Path,
    github: Mock,
    draft: bool,
) -> None:
    existing = entry(TAG)
    existing["draft"] = draft
    existing["body"] = "Release highlights written by the maintainer."
    existing["assets"] = [{"name": tag_push.name, "state": "uploaded"}]
    github.side_effect = [SOURCE.sha, json.dumps([[existing]])]
    release.publish(tag_push.parent)
    assert all(c.args[0] == "api" for c in github.call_args_list)


def test_old_tag_cannot_create_a_draft(tag_push: Path, github: Mock) -> None:
    github.side_effect = [SOURCE.sha, json.dumps([[entry("v999.0")]])]
    with pytest.raises(ValueError, match="does not advance"):
        release.publish(tag_push.parent)
    assert github.call_count == 2


def test_main_publishes_prerelease_before_linking_the_download(push: Path, github: Mock) -> None:
    wheel = build(PLUGIN, push, nightly=SOURCE)
    previous = entry("v1.2-beta")
    github.side_effect = [
        json.dumps([[previous]]),
        "created",
        json.dumps([[published(SOURCE), previous]]),
        "indexed",
    ]
    release.publish(push)
    _, created, _, indexed = github.call_args_list
    assert created.args[:4] == ("release", "create", NIGHTLY_TAG, str(wheel))
    assert indexed.args[:3] == ("release", "create", "nightly")
    encoded_name = wheel.name.replace("+", "%2B")
    for args in (created.args, indexed.args):
        assert "--prerelease" in args and "--latest=false" in args
        assert "--draft" not in args
        assert args[args.index("--target") + 1] == SOURCE.sha
        notes = args[args.index("--notes") + 1]
        assert f"/releases/download/{NIGHTLY_TAG}/{encoded_name}" in notes
        assert "/releases/latest" in notes
    assert created.args[created.args.index("--notes-start-tag") + 1] == previous["tag_name"]


@pytest.fixture
def full_history() -> list[release.Release]:
    index = entry(release.INDEX, prerelease=True)
    index["body"] = release.INDEX_MARKER
    builds = [archived(n) for n in range(1, release.HISTORY_SIZE + 1)]
    return [*builds, index, entry("v1.2-beta")]


def test_retry_repairs_index_before_expiring_only_the_oldest_managed_build(
    full_history: list[release.Release],
    github: Mock,
) -> None:
    oldest, second, *_ = full_history
    github.side_effect = [
        json.dumps([[*full_history, published(SOURCE)]]),
        "updated",
        oldest["target_commitish"],
        "deleted",
    ]
    release.publish_nightly(source_wheel(), SOURCE, STAMP)
    _, update, check, delete = github.call_args_list
    assert update.args[:3] == ("release", "edit", release.INDEX)
    assert NIGHTLY_TAG in update.args[-1]
    assert second["tag_name"] in update.args[-1]
    assert oldest["tag_name"] not in update.args[-1]
    assert update.args[-1].count("/releases/download/") == release.HISTORY_SIZE
    assert check.args[1].endswith("/git/ref/tags/" + oldest["tag_name"])
    assert delete == call(
        "release",
        "delete",
        oldest["tag_name"],
        "--repo",
        release.REPOSITORY,
        "--yes",
        "--cleanup-tag",
    )


def test_late_run_cannot_regress_the_download_link(github: Mock) -> None:
    newest = archived(1000)
    github.side_effect = [json.dumps([[published(SOURCE), newest]]), "indexed"]
    release.publish_nightly(source_wheel(), SOURCE, STAMP)
    notes = github.call_args.args[-1]
    assert notes.index(newest["tag_name"]) < notes.index(NIGHTLY_TAG)


@pytest.mark.parametrize("failure", ["upload", "index", "moved_tag"])
def test_failure_never_deletes_the_previous_build(
    full_history: list[release.Release],
    github: Mock,
    failure: str,
) -> None:
    responses: list[str | Exception] = [json.dumps([full_history])]
    if failure == "upload":
        responses.append(RuntimeError("upload"))
    else:
        responses.extend(["created", json.dumps([[*full_history, published(SOURCE)]])])
        responses.extend(
            [RuntimeError("index")] if failure == "index" else ["updated", "wrong-commit"],
        )
    github.side_effect = responses
    with pytest.raises((ValueError, RuntimeError), match=r"upload|index|moved tag"):
        release.publish_nightly(source_wheel(), SOURCE, STAMP)
    assert all(c.args[:2] != ("release", "delete") for c in github.call_args_list)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("tag_name", "nightly"),
        ("tag_name", "nightly-20261226-000000000000"),
        ("target_commitish", "main"),
        ("draft", True),
        ("prerelease", False),
        ("body", ""),
        ("author", {"login": "maintainer"}),
        ("assets", []),
        ("assets", [{"name": "unrelated.whl", "state": "uploaded"}]),
    ],
)
def test_unrelated_releases_are_never_retention_candidates(
    key: str,
    value: str | bool | dict[str, str] | list[release.Asset],
) -> None:
    candidate = published(SOURCE)
    changed = cast("release.Release", {**candidate, key: value})
    assert release.PublishedNightly.parse(changed) is None


def test_retry_of_completed_nightly_performs_no_writes(github: Mock) -> None:
    current = published(SOURCE)
    index = entry(release.INDEX, prerelease=True)
    index["body"] = release.index_notes(release.history({NIGHTLY_TAG: current}))
    github.return_value = json.dumps([[index, current]])
    release.publish_nightly(source_wheel(), SOURCE, STAMP)
    github.assert_called_once()
    assert github.call_args.args[0] == "api"


def test_old_retry_cannot_recreate_expired_tags(
    full_history: list[release.Release],
    github: Mock,
) -> None:
    github.return_value = json.dumps([[archived(release.HISTORY_SIZE + 1), *full_history]])
    release.publish_nightly(Path("unused"), Nightly(1, "e" * 40), STAMP)
    github.assert_called_once()


def test_manual_nightly_page_is_preserved(github: Mock) -> None:
    github.return_value = json.dumps([[entry("nightly", prerelease=True), published(SOURCE)]])
    with pytest.raises(ValueError, match="unrelated"):
        release.publish_nightly(source_wheel(), SOURCE, STAMP)
    github.assert_called_once()


def test_unexpected_release_file_is_not_linked(github: Mock) -> None:
    github.return_value = json.dumps([[published(SOURCE)]])
    with pytest.raises(ValueError, match="verify published"):
        release.publish_nightly(Path("other.whl"), SOURCE, STAMP)
    github.assert_called_once()


@pytest.mark.parametrize("problem", ["missing", "partial", "wrong-wheel"])
def test_incomplete_draft_requires_review(
    tag_push: Path,
    github: Mock,
    problem: str,
) -> None:
    draft = entry(TAG)
    draft["draft"] = True
    if problem == "partial":
        draft["assets"] = [{"name": tag_push.name, "state": "starter"}]
    elif problem == "wrong-wheel":
        draft["assets"] = [{"name": "other.whl", "state": "uploaded"}]
    github.side_effect = [SOURCE.sha, json.dumps([[draft]])]
    with pytest.raises(ValueError, match="existing draft"):
        release.publish(tag_push.parent)
    assert github.call_count == 2
