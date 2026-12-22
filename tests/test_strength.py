"""jobhunt/strength.py (2026-12-22): industries from one list and strength as dated, sourced data, never a paragraph."""
from __future__ import annotations

import json

import pytest

from jobhunt import strength
from jobhunt.store import Hunt

SRC = "https://example.com/annual-report"


@pytest.fixture
def hunt(tmp_path):
    h = Hunt(tmp_path / "hunt")
    h.add_company({"name": "星河科技"})
    return h


def test_an_ownership_is_not_an_industry():
    names = {n for x in strength.industries().values() for n in x[:2]}
    assert not names & {"央企", "地方国企", "国企", "外企", "民企"} and len(strength.industries()) >= 80


def test_industries_keep_only_listed_ones_in_order():
    assert strength.clean_industries(["ai", "banking", "ai"]) == ["ai", "banking"]


def test_a_figure_without_a_source_is_refused_and_one_with_it_is_kept(hunt):
    with pytest.raises(ValueError):
        hunt.fill("C1", {"facts": {"revenue": {"value": 100, "currency": "CNY"}}})
    hunt.fill("C1", {"industries": ["ai", "cloud"], "facts": {"listed": "yes", "revenue": {"value": 100, "currency": "CNY", "as_of": "2025-12", "source": SRC}}})
    c = hunt.company("C1")
    assert c["industries"] == ["ai", "cloud"] and c["facts"]["revenue"]["value"] == 100 and c["facts"]["listed"] == "yes"


def test_a_point_the_user_edited_stays_theirs_and_the_others_still_update(hunt):
    hunt.update_company("C1", {"facts": {"employees": {"value": 500}}})
    hunt.fill("C1", {"facts": {"employees": {"value": 900, "source": SRC}, "founded": 2015}})
    f = hunt.company("C1")["facts"]
    assert f["employees"]["value"] == 500 and f["founded"] == 2015
    hunt.update_company("C1", {"facts": {"founded": ""}})
    assert "founded" not in hunt.company("C1")["facts"] and hunt.company("C1")["facts"]["employees"]["value"] == 500


def test_facts_are_plain_json(hunt):
    json.dumps(hunt.company("C1"))
