"""The tables' views (docs/JOB_HUNT.md, 2026-10-19): kept with the data, cleaned on the way in."""
from __future__ import annotations

import json

import pytest

from jobhunt.views import Views, clean_table, clean_view
from test_hunt import live  # noqa: F401


def test_the_deadline_column_from_before_becomes_the_next_step():
    v = clean_view({"columns": [{"key": "role"}, {"key": "deadline", "width": 130}, {"key": "sent"}, {"key": "events", "width": 250, "wrap": True}],
                    "filters": [{"key": "deadline", "op": "before", "value": "2026-11-01"}, {"key": "status", "op": "is", "value": ["saved"]}],
                    "sorts": [{"key": "deadline", "dir": "asc"}]}, 1)
    assert [c["key"] for c in v["columns"]] == ["role", "events", "sent"]          # in the deadline's place, its own width
    assert v["columns"][1] == {"key": "events", "width": 250, "hidden": False, "wrap": True}
    assert [f["key"] for f in v["filters"]] == ["status"] and v["sorts"] == [{"key": "events", "dir": "asc"}]


def test_frozen_columns_are_a_count_from_the_left_and_the_title_by_default():
    assert clean_view({}, 1)["freeze"] == 1                                    # the title stays while the table scrolls sideways
    assert clean_view({"freeze": 0}, 1)["freeze"] == 0 and clean_view({"freeze": 3}, 1)["freeze"] == 3
    for bad in (-1, 99, "2", True, 1.5):
        assert clean_view({"freeze": bad}, 1)["freeze"] == 1


def test_views_are_cleaned_and_kept_with_the_data(tmp_path):
    vs = Views(tmp_path / "hunt")
    assert vs.all() == {}                                                      # nothing saved: the window's defaults
    saved = vs.save("apps", {"active": "v9", "views": [
        {"id": "v1", "name": "  进行中 ", "layout": "table",
         "columns": [{"key": "role", "width": 20}, {"key": "status", "width": 5000, "hidden": 1}, {"key": "role"}, {"key": "Bad Key!"}],
         "filters": [{"key": "status", "op": "is", "value": ["saved", "applied"]}, {"key": "status", "op": "explode"}],
         "sorts": [{"key": "batch", "dir": "desc"}, {"key": "role", "dir": "sideways"}], "group": "status"},
        {"id": "v1", "name": "", "layout": "gallery"}]})
    v1, v2 = saved["views"]
    assert saved["active"] == "v1"                                             # an unknown active view falls back to the first
    assert v1["name"] == "进行中" and v1["group"] == "status"
    assert v1["columns"] == [{"key": "role", "width": 60, "hidden": False, "wrap": False},     # widths kept in range,
                             {"key": "status", "width": 900, "hidden": True, "wrap": False}]   # a key once, bad keys dropped
    assert v1["filters"] == [{"key": "status", "op": "is", "value": ["saved", "applied"]}]
    assert v1["sorts"] == [{"key": "batch", "dir": "desc"}, {"key": "role", "dir": "asc"}]
    assert v2["id"] != "v1" and v2["layout"] == "table" and v2["name"]       # ids stay unique; a known layout
    on_disk = json.loads((tmp_path / "hunt" / "views.json").read_text(encoding="utf-8"))
    assert on_disk["apps"] == saved and Views(tmp_path / "hunt").all()["apps"] == saved
    vs.save("companies", {"views": [{"id": "v1", "name": "全部公司"}]})
    assert set(vs.all()) == {"apps", "companies"}                             # one table's save leaves the others
    with pytest.raises(ValueError):
        clean_table({"views": []})                                            # a table keeps at least one view
    with pytest.raises(KeyError):
        vs.save("nonsense", {"views": [{"id": "v1"}]})


def test_the_window_saves_views_through_the_api(live):
    code, tb = live.req("PUT", "/api/hunt/views/apps", {"active": "v2", "views": [{"id": "v1", "name": "进行中"}, {"id": "v2", "name": "全部", "layout": "board", "group": "status"}]})
    assert code == 200 and tb["active"] == "v2"
    assert live.req("GET", "/api/hunt/views")[1]["apps"]["views"][1]["layout"] == "board"
    lay = [{"id": f"v{i}", "name": x, "layout": x} for i, x in enumerate(("table", "board", "calendar", "gantt", "map"), 1)]
    assert [v["layout"] for v in live.req("PUT", "/api/hunt/views/apps", {"views": lay})[1]["views"]] == ["table", "board", "calendar", "gantt", "map"]
    assert live.req("PUT", "/api/hunt/views/apps", {"views": []})[0] == 400
    assert live.req("PUT", "/api/hunt/views/nope", {"views": [{"id": "v1"}]})[0] == 404


def test_a_default_views_name_its_grouping_and_long_lists_are_kept():
    """Dropped, a default view kept the language it was saved in, "No grouping" came undone at every start, and views
    past the 20th and names past 40 characters were cut without a word (review, 2026-12-24)."""
    v = clean_view({"id": "v1", "name": "全部", "src": "All", "by_type": True, "empties": False}, 1)
    assert (v["src"], v["by_type"], v["empties"]) == ("All", True, False)
    assert clean_view({"name": "看板"}, 1)["src"] == "Board"                    # saved before `src` was kept
    assert "src" not in clean_view({"name": "我的视图"}, 1) and "empties" not in clean_view({}, 1)
    tb = clean_table({"views": [{"id": f"v{i}", "name": "长" * 80} for i in range(100)]})
    assert len(tb["views"]) == 100 and tb["views"][99]["name"] == "长" * 80
    f = clean_view({"filters": [{"key": "nature", "op": "is", "value": [f"n{i}" for i in range(60)]}]}, 1)["filters"][0]
    assert len(f["value"]) == 60
