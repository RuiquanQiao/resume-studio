"""resume.yaml storage and the data model."""
from __future__ import annotations

from core.store import YamlStore, fingerprint, merge_into, to_plain
from resume import langs as L, model
from resume.service import Conflict, Studio

import pytest


def test_partial_update_keeps_comments_and_style(data_file):
    before = data_file.read_text(encoding="utf-8")
    st = Studio(data_file)
    doc, _ = st.store.load()
    entry = to_plain(model.get_item(doc, "entry", "EXP-002"))
    entry["subtitle"]["en"] = "Founder"
    st.update_item("entry", "EXP-002", entry, fingerprint(model.get_item(doc, "entry", "EXP-002")))
    after = data_file.read_text(encoding="utf-8")
    assert after.startswith("# Resume Studio sample data.")          # header comment survives
    assert "subtitle: {en: Founder, zh: 独立开发}" in after            # flow style survives
    changed = [(a, b) for a, b in zip(before.splitlines(), after.splitlines()) if a != b]
    # nothing else rewritten (an older file's schema number goes up with its first save)
    assert [c for c in changed if not c[0].startswith("schema_version:")] == [
        ("    subtitle: {en: Solo developer, zh: 独立开发}", "    subtitle: {en: Founder, zh: 独立开发}")]


def test_stale_base_is_rejected(data_file):
    st = Studio(data_file)
    with pytest.raises(Conflict):
        st.update_item("entry", "EXP-002", {"id": "EXP-002", "section": "projects", "title": "x"}, "deadbeef")


def test_history_snapshot_on_save(data_file):
    st = Studio(data_file)
    doc, _ = st.store.load()
    st.store.save(doc)
    assert list((data_file.parent / "resume-studio-data" / "history").glob("*.yaml"))


def test_rename_entry_updates_versions(data_file):
    st = Studio(data_file)
    doc, _ = st.store.load()
    e = to_plain(model.get_item(doc, "entry", "EXP-003"))
    e["id"] = "MY-OWN-ID"
    st.update_item("entry", "EXP-003", e, None)
    doc, _ = st.store.load()
    for v in doc["subsets"][1:]:
        assert "EXP-003" not in v["entries"] and "MY-OWN-ID" in v["entries"]


def test_delete_entry_removes_references(data_file):
    st = Studio(data_file)
    st.delete_entry("EXP-002")
    doc, _ = st.store.load()
    assert model.get_item(doc, "entry", "EXP-002") is None
    assert all("EXP-002" not in v.get("entries", []) for v in doc["subsets"])


def test_merge_into_list_reuses_maps():
    store = YamlStore.__new__(YamlStore)
    YamlStore.__init__(store, "unused.yaml")
    doc = store.parse("a:\n  - {x: 1}  # keep\n  - {x: 2}\n")
    merge_into(doc, {"a": [{"x": 1}, {"x": 3}]})
    assert "# keep" in store.dump(doc)


def test_text_helpers():
    assert model.tr({"en": "A", "zh": "甲"}, "zh") == "甲"
    assert model.tr({"en": "A"}, "zh") == "A"           # falls back to any language
    assert model.tr("plain", "zh") == "plain"
    assert model.fmt_date("2025-07", "en") == "Jul 2025"
    assert model.fmt_date("2025-07", "zh") == "2025.07"
    assert model.fmt_date("present", "zh") == "至今"
    assert model.date_range({"start": "2025-01", "end": "present"}, "en") == "Jan 2025 – Present"
    # 2026-10-31: no free-text date any more; Chinese "至今" follows the start with no dash; an end not reached
    # yet says so in each language
    assert model.date_range({"start": "2026-09", "end": "present"}, "zh") == "2026.09至今"
    assert model.date_range({"start": "2026-09", "end": "至今"}, "zh-TW") == "2026.09至今"
    assert model.date_range({"start": "2026-09", "end": "present"}, "ja") == "2026.09 – 現在"
    assert model.date_range({"start": "2025-07", "end": "2027-06", "expected": True}, "zh") == "2025.07 – 2027.06（预计）"
    assert model.date_range({"start": "2025-07", "end": "2027-06", "expected": True}, "en") == "Jul 2025 – Jun 2027 (expected)"
    assert model.date_range({"start": "2025-07", "end": "present", "expected": True}, "en") == "Jul 2025 – Present"
    assert model.date_range({"start": "2025-01", "date": "Summer 2025"}, "en") == "Jan 2025"   # an old free-text date is ignored
    assert set(L.EXPECTED) == set(L.LANGS)


def test_view_never_contains_fact_layer(data_file):
    st = Studio(data_file)
    doc, _ = st.store.load()
    for v in doc["subsets"]:
        view = model.build_view(doc, to_plain(v))
        flat = str(view)
        for e in doc["entries"]:
            notes = str(e.get("notes") or "").strip()
            if notes:
                assert notes.splitlines()[0] not in flat
        assert "evidence" not in flat


def test_view_order_hidden_sections_and_accent(data_file):
    st = Studio(data_file)
    doc, _ = st.store.load()
    v = to_plain(model.get_item(doc, "subset", "RES-TECH-EN"))
    v["entries"] = ["EXP-003", "EXP-002", "EXP-001", "MISSING"]
    v["sections"] = ["projects", "education"]
    v["hide_sections"] = ["skills"]
    v["layout"] = {"accent": "#abcdef"}
    view = model.build_view(doc, v)
    assert [s["id"] for s in view["sections"]] == ["projects", "education"]
    assert [e["id"] for e in view["sections"][0]["entries"]] == ["EXP-003", "EXP-002"]
    assert view["layout"]["accent"] == "ABCDEF"


def test_validate_and_ids(data_file):
    st = Studio(data_file)
    doc, _ = st.store.load()
    assert model.validate(doc) == []
    assert model.next_entry_id(doc) == "EXP-006"                      # one counter, whatever the section
    model.get_item(doc, "subset", "RES-TECH-EN")["entries"].append("EXP-404")
    warned = model.validate(doc)   # by the subset's name, never an internal id
    assert len(warned) == 1 and model.get_item(doc, "subset", "RES-TECH-EN")["label"] in warned[0] and "EXP-404" not in warned[0]


def test_moving_section_keeps_the_id(data_file):
    st = Studio(data_file)
    doc, _ = st.store.load()
    e = to_plain(model.get_item(doc, "entry", "EXP-003"))
    e["section"] = "experience"
    st.update_item("entry", "EXP-003", e, None)
    doc, _ = st.store.load()
    assert model.get_item(doc, "entry", "EXP-003")["section"] == "experience"


def test_all_is_the_full_set(data_file):
    st = Studio(data_file)
    doc, _ = st.store.load()
    all_view = model.build_view(doc, to_plain(model.get_subset(doc, "ALL")))
    ids = [e["id"] for sec in all_view["sections"] for e in sec["entries"]]
    assert sorted(ids) == sorted(str(e["id"]) for e in doc["entries"])
    assert all_view["profile"]["headline"] == "MSc Computer Science student"
    assert len(all_view["profile"]["contacts"]) == 3
    zh = model.build_view(doc, to_plain(model.get_subset(doc, "RES-TECH-ZH")))
    assert [c["label"] for c in zh["profile"]["contacts"]] == ["email", "github"]   # hide_contacts
    assert zh["profile"]["headline"].startswith("计算机硕士在读 · ")


def test_deleting_a_job_drops_its_preview_builds(data_file):
    st = Studio(data_file)
    names = ["ALL", "ALL@zh", "RES-TECH-EN", "RES-TECH-EN@zh", "RES-TECH-ZH", "RES-OLD"]
    for name in names:
        (st.build_root / name).mkdir(parents=True)
        (st.build_root / name / "main.pdf").write_bytes(b"%PDF")
    (data_file.parent / "exports").mkdir()
    (data_file.parent / "exports" / "RES-TECH-EN.pdf").write_bytes(b"%PDF")
    st.delete_subset("RES-TECH-EN")
    assert sorted(p.name for p in st.build_root.iterdir()) == ["ALL", "ALL@zh", "RES-TECH-ZH"]   # RES-OLD: an older leftover
    assert (data_file.parent / "exports" / "RES-TECH-EN.pdf").exists()                        # exports are the user's


def test_renaming_a_job_renames_its_preview_builds(data_file):
    st = Studio(data_file)
    for name in ["RES-TECH-EN", "RES-TECH-EN@zh", "RES-NEW"]:   # RES-NEW: a stale leftover with the new ID
        (st.build_root / name).mkdir(parents=True)
        (st.build_root / name / "main.pdf").write_bytes(name.encode())
    v = to_plain(model.get_item(st.store.load()[0], "subset", "RES-TECH-EN"))
    v["id"] = "RES-NEW"
    st.update_item("subset", "RES-TECH-EN", v, None)
    assert sorted(p.name for p in st.build_root.iterdir()) == ["RES-NEW", "RES-NEW@zh"]
    assert (st.build_root / "RES-NEW" / "main.pdf").read_bytes() == b"RES-TECH-EN"


def test_all_is_reserved(data_file):
    st = Studio(data_file)
    with pytest.raises(ValueError):
        st.delete_subset("ALL")
    v = to_plain(model.get_item(st.store.load()[0], "subset", "RES-TECH-EN"))
    v["id"] = "ALL"
    with pytest.raises(ValueError):
        st.update_item("subset", "RES-TECH-EN", v, None)
    vid, s = st.create_subset("ALL", None, "AI Agent 工程师")
    v = next(x for x in s["doc"]["subsets"] if x["id"] == vid)
    assert vid == "SUB-001" and v["label"] == "AI Agent 工程师"
    assert v["entries"] == [e["id"] for e in s["doc"]["entries"]]   # starts with everything ticked
    assert v["headline"] == ""                                        # but not ALL's headline
    vid, s = st.create_subset(None, None, "管培生")
    assert vid == "SUB-002" and next(x for x in s["doc"]["subsets"] if x["id"] == vid)["entries"] == []


def test_section_order_belongs_to_the_version(data_file):
    st = Studio(data_file)
    doc = st.store.load()[0]
    ids = [str(s["id"]) for s in doc["sections"]]
    all_v = to_plain(model.get_subset(doc, "ALL"))
    all_v["sections"] = list(reversed(ids))
    st.update_item("subset", "ALL", all_v, None)
    for src in (None, "ALL"):                                   # blank or from ALL: ALL's order
        vid, s = st.create_subset(src, None, "x")
        assert next(x for x in s["doc"]["subsets"] if x["id"] == vid)["sections"] == list(reversed(ids))
    job = to_plain(model.get_item(st.store.load()[0], "subset", vid))
    job["sections"] = [ids[1]]
    st.update_item("subset", vid, job, None)
    vid2, s = st.create_subset(vid, None, "copy")              # a copy keeps its job's order
    assert next(x for x in s["doc"]["subsets"] if x["id"] == vid2)["sections"] == [ids[1]]
    order = model.section_order(s["doc"], job)                  # unlisted sections go last
    assert order[0] == ids[1] and sorted(order) == sorted(ids)


def test_older_files_call_subsets_versions(tmp_path):
    f = tmp_path / "resume.yaml"
    f.write_text("schema_version: 1\n"
                 "profile: {name: X}\n"
                 "entries: []\n"
                 "# the resumes I send\n"
                 "versions:\n"
                 "  - {id: ALL, label: All entries}\n"
                 "  - {id: JOB-004, label: Backend}  # mine\n"
                 "settings: {languages: [en]}\n", encoding="utf-8")
    st = Studio(f)
    assert [v["id"] for v in st.state()["doc"]["subsets"]] == ["ALL", "JOB-004"]   # read as subsets in memory
    assert "versions:" in f.read_text(encoding="utf-8")
    st.ensure_file()                                      # at startup the file itself is brought up to date
    text = f.read_text(encoding="utf-8")
    assert "versions" not in text and f"schema_version: {model.SCHEMA_VERSION}" in text
    assert text.index("# the resumes I send\nsubsets:") < text.index("settings:")   # same place, comments kept
    assert "# mine" in text
    vid, _ = st.create_subset(None, None, "Data")
    assert vid == "SUB-005"                               # numbering goes on from the older JOB- ids
    # an older tool writing the old key again next to the new one loses nothing
    f.write_text(f.read_text(encoding="utf-8") + "versions:\n  - {id: OLD-1, label: Old}\n", encoding="utf-8")
    assert [v["id"] for v in st.state()["doc"]["subsets"]] == ["ALL", "JOB-004", "SUB-005", "OLD-1"]


def test_files_without_all_still_get_it(tmp_path):
    f = tmp_path / "resume.yaml"
    f.write_text("schema_version: 1\n"
                 "profile: {name: X, headline: Old}\n"
                 "entries: []\n"
                 "versions:\n"                                   # the older name, read as subsets
                 "  - {id: RES-A, label: A, entries: []}\n", encoding="utf-8")
    st = Studio(f)
    s = st.state()
    assert [v["id"] for v in s["doc"]["subsets"]] == ["ALL", "RES-A"]
    assert "ALL" not in f.read_text(encoding="utf-8")                  # reading never writes
    doc, _ = st.store.load()
    assert model.build_view(doc, to_plain(model.get_item(doc, "subset", "RES-A")))["profile"]["headline"] == "Old"
    st.update_item("subset", "ALL", {"id": "ALL", "template": "modern"}, None)
    assert model.get_item(st.store.load()[0], "subset", "ALL")["template"] == "modern"


def test_skeleton_starts_with_all_only():
    sk = model.skeleton()
    assert [v["id"] for v in sk["subsets"]] == ["ALL"] and "headline" not in sk["profile"]


def test_move_entry_reorders_library_within_section(data_file):
    st = Studio(data_file)
    s = st.move_entry("EXP-003", -1)
    order = [e["id"] for e in s["doc"]["entries"]]
    assert order.index("EXP-003") < order.index("EXP-002")
    s = st.move_entry("EXP-003", -1)                                    # EXP-001 is another section
    assert [e["id"] for e in s["doc"]["entries"]] == order


def test_bullets_per_language():
    assert model.bullet_text({"en": "A", "zh": ""}, "zh") == ""          # '' hides it in Chinese
    assert model.bullet_text({"en": "A"}, "zh") == "A"                   # missing key falls back
    assert model.bullet_text("plain", "zh") == "plain"
    e = {"title": {"en": "Proj"}, "bullets": [{"en": "A", "zh": "甲"}, {"en": "B"}, {"en": "C", "zh": ""}, "Built it"]}
    assert model.missing_text(e, "zh") == {"fields": ["title"], "bullets": [1, 3]}   # plain English text counts too
    assert model.missing_text(e, "en") == {}
    assert model.missing_text({"title": "QuizLoom", "bullets": []}, "zh") == {}    # a shared name is fine
