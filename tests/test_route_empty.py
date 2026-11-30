"""A read route's "came back empty" rule (autofill/route.py): a section that had entries and now reads as empty means
a page that signed out or a redesign. 拼多多 (2026-11-30): the online resume was still empty, the first read kept
basics as {"headline": "", "about": ""}, and every "Check for updates" after it failed with "basics came back empty"
(an empty dict of empty values counted as "had"), so the window asked the user, who was signed in, to sign in again."""
from __future__ import annotations

import pytest

from autofill import route
from autofill.sites import PRESETS

PAGE = "https://careers.example.com/resume"
ROUTE = {"pages": [{"url": PAGE, "reads": ["basics", "education"], "script": "async (h) => ({})"}]}


class FakeBrowser:
    def __init__(self, out: dict):
        self.out = out

    def open(self, url: str) -> dict:
        return {"url": url}

    def run_script(self, script: str, timeout: float = 60.0) -> dict:
        return self.out


def judge(site, url, deep=False):
    return None, "no sign-in check is recorded"


def read(out: dict, base: dict | None):
    return route.run(FakeBrowser(out), PRESETS["linkedin"], ROUTE, base, judge=judge)


EMPTY = {"basics": {"headline": "", "about": ""}, "items": [], "skills": []}


def test_an_empty_profile_read_again_is_no_failure():
    cur, scope = read(EMPTY, {"basics": {"headline": "", "about": ""}, "items": [], "skills": []})
    assert scope == ["basics", "education"] and not any(cur["basics"].values())


def test_a_section_that_had_something_and_reads_empty_still_fails():
    with pytest.raises(route.RouteBroken):
        read(EMPTY, {"basics": {"headline": "", "about": "Builds agents."}, "items": [], "skills": []})
    with pytest.raises(route.RouteBroken):
        read(EMPTY, {"basics": {}, "items": [{"section": "education", "fields": {"org": "ANU"}}], "skills": []})
