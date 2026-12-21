from __future__ import annotations

import io
import json
import tempfile
import types
import unittest
import urllib.error
import urllib.parse
from pathlib import Path

from installer.runtime import release_notes

REPOSITORY = "https://github.com/thelegendtubaguy/valve-oil"


def body(*lines: str, contributors: bool = True) -> str:
    """A release's text as the maintainer edits it from GitHub's generated notes."""
    text = "## What's Changed\n" + "".join(f"{line}\n" for line in lines)
    if contributors:
        text += "\n## New Contributors\n* @someone made their first contribution in https://github.com/x/y/pull/1\n"
    return text + "\n\n**Full Changelog**: https://github.com/x/y/compare/v1...v2"


def release(version: str, *lines: str, **flags) -> dict:
    return {"tag_name": f"v{version}", "body": body(*lines), "draft": False, "prerelease": False,
            "assets": [{"name": "valve-oil.tar.gz", "uploader": {"login": "github-actions[bot]"}}], **flags}


class _Response(io.BytesIO):
    def __init__(self, data: bytes, etag: str):
        super().__init__(data)
        self.headers = {"ETag": etag}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class FakeGitHub:
    """GitHub's release list, newest first, answering a page's ETag with 304 while it hasn't changed."""

    def __init__(self, releases: list[dict]):
        self.releases = releases
        self.requests: list[tuple[int, str | None]] = []
        self.down = False

    def __call__(self, request, timeout=0):
        url = urllib.parse.urlsplit(request.full_url)
        self.assertEqual(f"{url.scheme}://{url.netloc}{url.path}",
                         "https://api.github.com/repos/thelegendtubaguy/valve-oil/releases")
        query = dict(urllib.parse.parse_qsl(url.query))
        page, size = int(query["page"]), int(query["per_page"])
        etag_sent = request.get_header("If-none-match")
        self.requests.append((page, etag_sent))
        if self.down:
            raise urllib.error.URLError("offline")
        data = json.dumps(self.releases[(page - 1) * size:page * size]).encode()
        etag = f'W/"{hash(data)}"'
        if etag_sent == etag:
            raise urllib.error.HTTPError(request.full_url, 304, "Not Modified", {}, None)
        return _Response(data, etag)

    @staticmethod
    def assertEqual(first, second):
        if first != second:
            raise AssertionError(f"{first!r} != {second!r}")


class ReleaseNotesTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory(prefix="release-notes-")
        self.addCleanup(home.cleanup)
        self.paths = types.SimpleNamespace(printer_data_root=Path(home.name) / "printer_data")

    def notes(self, installed: str, latest: str):
        return release_notes.notes_for(self.paths, installed=installed, latest=latest)

    def test_only_the_whats_changed_lines_are_shown_without_their_authors(self):
        # Operators see the maintainer's edited What's Changed lines: no author, no contributor list, no changelog link.
        changes = release_notes.changes_from_body(body(
            "* Lower the install memory floor by @thelegendtubaguy in https://github.com/thelegendtubaguy/Valve-Oil/pull/851",
            "* Bump setup-uv by @dependabot[bot] in https://github.com/thelegendtubaguy/Valve-Oil/pull/860",
            "- A line the maintainer wrote by hand",
            "Some prose under the list",
        ))
        self.assertEqual(changes, [
            {"title": "Lower the install memory floor", "url": f"{REPOSITORY}/pull/851"},
            {"title": "Bump setup-uv", "url": f"{REPOSITORY}/pull/860"},
            {"title": "A line the maintainer wrote by hand", "url": None},
        ])
        self.assertEqual(release_notes.changes_from_body("Just text, no sections"), [])
        self.assertEqual(release_notes.changes_from_body(""), [])

    def test_the_releases_after_the_installed_one_are_shown_newest_first(self):
        github = FakeGitHub([
            release("26.12.22.1", "* Third by @a in https://github.com/x/y/pull/3"),
            {"tag_name": "prerelease", "body": body("* A dev build"), "prerelease": True, "draft": False},
            release("26.12.21.2"),  # published, its notes not written yet
            release("26.12.21.1", "* Second by @a in https://github.com/x/y/pull/2", "* Also second"),
            release("26.12.20.1", "* Installed by @a in https://github.com/x/y/pull/1"),
        ])
        release_notes.prefetch(self.paths, installed="26.12.20.1", latest="26.12.22.1", urlopen=github)
        notes, more = self.notes("26.12.20.1", "26.12.22.1")
        self.assertEqual(notes, (
            {"version": "26.12.22.1", "changes": [{"title": "Third", "url": f"{REPOSITORY}/pull/3"}]},
            {"version": "26.12.21.1", "changes": [{"title": "Second", "url": f"{REPOSITORY}/pull/2"},
                                                   {"title": "Also second", "url": None}]},
        ))
        self.assertIsNone(more)
        # Only up to the latest release the check found.
        self.assertEqual([note["version"] for note in self.notes("26.12.20.1", "26.12.21.1")[0]], ["26.12.21.1"])
        # Nothing for a printer that's up to date, or one whose installed release isn't known.
        self.assertEqual(self.notes("26.12.22.1", "26.12.22.1"), ((), None))
        self.assertEqual(self.notes(None, "26.12.22.1"), ((), None))

    def test_github_is_asked_only_as_far_as_the_installed_release_and_unchanged_pages_cost_nothing(self):
        # GitHub allows an address 60 requests an hour without a login; a page that hasn't changed answers 304, which
        # doesn't count.
        releases = [release(f"26.12.{day}.1", f"* Day {day}") for day in range(25, 0, -1)]
        github = FakeGitHub(releases)
        release_notes.prefetch(self.paths, installed="26.12.18.1", latest="26.12.25.1", urlopen=github)
        self.assertEqual(github.requests, [(1, None)])
        release_notes.prefetch(self.paths, installed="26.12.18.1", latest="26.12.25.1", urlopen=github)
        self.assertEqual(github.requests[1][0], 1)
        self.assertIsNotNone(github.requests[1][1])
        self.assertEqual(len(self.notes("26.12.18.1", "26.12.25.1")[0]), 7)
        # A printer further behind reads on, up to 30 releases.
        release_notes.prefetch(self.paths, installed="26.12.1.1", latest="26.12.25.1", urlopen=github)
        self.assertEqual([page for page, _ in github.requests[2:]], [1, 2, 3])
        notes, more = self.notes("26.12.1.1", "26.12.25.1")
        self.assertEqual(len(notes), 24)
        self.assertIsNone(more)

    def test_a_printer_further_behind_than_the_notes_reach_gets_githubs_compare_page(self):
        releases = [release(f"26.{month}.1.1", f"* Month {month}") for month in range(40, 0, -1)]
        release_notes.prefetch(self.paths, installed="26.1.1.1", latest="26.40.1.1", urlopen=FakeGitHub(releases))
        notes, more = self.notes("26.1.1.1", "26.40.1.1")
        self.assertEqual(len(notes), 30)
        self.assertEqual(more, f"{REPOSITORY}/compare/v26.1.1.1...v26.40.1.1")

    def test_github_out_of_reach_keeps_the_notes_already_read(self):
        github = FakeGitHub([release("26.12.21.1", "* New"), release("26.12.20.1", "* Old")])
        release_notes.prefetch(self.paths, installed="26.12.20.1", latest="26.12.21.1", urlopen=github)
        github.down = True
        release_notes.prefetch(self.paths, installed="26.12.20.1", latest="26.12.21.1", urlopen=github)
        self.assertEqual(self.notes("26.12.20.1", "26.12.21.1")[0][0]["changes"], [{"title": "New", "url": None}])
        # A cache that can't be read shows nothing, and the next fetch writes it again.
        release_notes.cache_path(self.paths).write_text("not json", encoding="utf-8")
        self.assertEqual(self.notes("26.12.20.1", "26.12.21.1"), ((), None))
        github.down = False
        release_notes.prefetch(self.paths, installed="26.12.20.1", latest="26.12.21.1", urlopen=github)
        self.assertEqual(len(self.notes("26.12.20.1", "26.12.21.1")[0]), 1)

    def test_github_is_not_asked_without_a_newer_release(self):
        github = FakeGitHub([release("26.12.20.1", "* Installed")])
        release_notes.prefetch(self.paths, installed="26.12.20.1", latest="26.12.20.1", urlopen=github)
        release_notes.prefetch(self.paths, installed="26.12.20.1", latest=None, urlopen=github)
        self.assertEqual(github.requests, [])


if __name__ == "__main__":
    unittest.main()
