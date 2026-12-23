"""A subset's versions: kept when the user says so, compared, previewed and gone back to."""
from __future__ import annotations

import json

import pytest

from core.store import to_plain
from resume import model
from resume.service import Studio


def edit_entry(st: Studio, eid: str, fn) -> None:
    e = to_plain(model.get_item(st.store.load()[0], "entry", eid))
    fn(e)
    st.update_item("entry", eid, e, None)


def edit_subset(st: Studio, sid: str, fn) -> None:
    v = to_plain(model.get_item(st.store.load()[0], "subset", sid))
    fn(v)
    st.update_item("subset", sid, v, None)


def pick(status: dict) -> dict:
    return {k: status.get(k) for k in ("count", "latest", "changed", "same_as", "names", "next", "last_sent")}


def test_a_version_freezes_what_the_subset_renders(data_file):
    st = Studio(data_file)
    assert pick(st.state()["subset_versions"]["RES-TECH-EN"]) == {"count": 0, "latest": None, "changed": True, "same_as": None,
                                                                  "names": {}, "next": "1.1", "last_sent": None}
    r = st.commit_subset("RES-TECH-EN", "  sent to the first round  ", sent=True)
    assert r["created"] and r["made"]["n"] == 1 and r["made"]["note"] == "sent to the first round" and r["made"]["name"] == "1.1"
    assert pick(st.state()["subset_versions"]["RES-TECH-EN"]) == {"count": 1, "latest": 1, "changed": False, "same_as": 1,
                                                                  "names": {"1": "1.1"}, "next": "1.1", "last_sent": 1}
    assert not st.commit_subset("RES-TECH-EN", sent=True)["created"]     # nothing changed: no new version

    # the fact layer, the name and the linked postings are not what was sent
    edit_entry(st, "EXP-002", lambda e: e.update(notes="private story", evidence=["E:/x"],
                                                 interview=[{"q": "Why?", "a": "private answer"}]))
    edit_subset(st, "RES-TECH-EN", lambda v: v.update(label="Renamed", postings=[{"tool": "career-ops", "id": "9"}]))
    assert st.state()["subset_versions"]["RES-TECH-EN"]["changed"] is False
    stored = json.loads((data_file.parent / "resume-studio-data/subsets/RES-TECH-EN.json").read_text(encoding="utf-8"))
    assert "private story" not in json.dumps(stored, ensure_ascii=False) and "notes" not in stored["versions"][0]["content"]["entries"][0]
    assert "private answer" not in json.dumps(stored, ensure_ascii=False)          # nor the mock interview

    # a shared entry it uses changed: this subset changed, one that doesn't use it didn't
    st.commit_subset("RES-TECH-ZH")
    edit_entry(st, "EXP-002", lambda e: e["bullets"].append({"en": "Shipped v2", "zh": "上线第二版"}))
    sv = st.state()["subset_versions"]
    zh_uses = "EXP-002" in model.get_item(st.store.load()[0], "subset", "RES-TECH-ZH").get("entries", [])
    assert sv["RES-TECH-EN"]["changed"] is True and sv["RES-TECH-ZH"]["changed"] is zh_uses
    assert st.commit_subset("RES-TECH-EN", "v2")["made"]["n"] == 2
    assert [v["n"] for v in st.subset_versions("RES-TECH-EN")["versions"]] == [2, 1]   # newest first


def test_compare_shows_what_changed_per_entry(data_file):
    st = Studio(data_file)
    st.commit_subset("RES-TECH-EN")
    edit_entry(st, "EXP-002", lambda e: e["bullets"].append({"en": "Shipped v2", "zh": "上线第二版"}))
    edit_subset(st, "RES-TECH-EN", lambda v: (v.update(template="modern"), v["entries"].remove(v["entries"][0])))
    items = st.compare_versions("RES-TECH-EN", 1)["items"]
    kinds = {(i["kind"], i["status"]) for i in items}
    assert ("subset", "changed") in kinds and ("entry", "removed") in kinds
    exp2 = next(i for i in items if i["id"] == "EXP-002")
    assert "Shipped v2" in exp2["after"] and "Shipped v2" not in exp2["before"]
    st.commit_subset("RES-TECH-EN")
    assert st.compare_versions("RES-TECH-EN", 1, 2)["items"] == items            # between two versions too
    assert st.compare_versions("RES-TECH-EN", 2)["items"] == []                   # now = v2


def test_a_version_renders_as_it_was_and_exports_beside_the_current_one(data_file):
    st = Studio(data_file)
    st.commit_subset("RES-TECH-EN", sent=True)
    edit_subset(st, "RES-TECH-EN", lambda v: v.update(headline={"en": "Something else entirely"}))
    r = st.render_version("RES-TECH-EN", 1)
    assert r["ok"] and r["pages"] == 1 and r["version"] == 1 and r["images"] >= 1
    assert st.page_image("RES-TECH-EN", 1, 1) is not None and st.pdf_path("RES-TECH-EN", 1).exists()
    ex = st.export("RES-TECH-EN", 1)
    assert ex["exported"]["pdf"].endswith("RES-TECH-EN-v1.1.pdf")             # named as the window shows it
    st.restore_version("RES-TECH-EN", 1)                                          # now kept as an unsent copy (2)
    assert st.export("RES-TECH-EN", 2)["exported"]["pdf"].endswith("RES-TECH-EN-copy-2.pdf")


def test_going_back_keeps_now_as_a_version_and_says_who_else_is_affected(data_file):
    st = Studio(data_file)
    st.commit_subset("RES-TECH-EN", sent=True)
    before = json.dumps(to_plain(model.get_item(st.store.load()[0], "entry", "EXP-002")), ensure_ascii=False)
    edit_entry(st, "EXP-002", lambda e: (e["bullets"].append({"en": "Shipped v2"}), e.update(notes="newer notes", interview=[{"q": "Why?", "a": "kept"}])))
    edit_subset(st, "RES-TECH-EN", lambda v: v.update(template="modern", label="Kept name"))
    impact = st.restore_impact("RES-TECH-EN", 1)
    assert impact["entries"] and not impact["profile"]
    users = [v.get("label") for v in st.store.load()[0]["subsets"]
             if v["id"] not in ("ALL", "RES-TECH-EN") and "EXP-002" in (v.get("entries") or [])]
    assert impact["others"] == users

    s = st.restore_version("RES-TECH-EN", 1)
    sub = next(v for v in s["doc"]["subsets"] if v["id"] == "RES-TECH-EN")
    assert sub["template"] != "modern" and sub["label"] == "Kept name"           # the name stays
    e = to_plain(model.get_item(st.store.load()[0], "entry", "EXP-002"))
    assert e["notes"] == "newer notes"                                            # the fact layer stays
    assert e["interview"] == [{"q": "Why?", "a": "kept"}]                         # and so does the mock interview
    assert "Shipped v2" not in json.dumps(e) and json.loads(before)["bullets"] == e["bullets"]
    vs = st.subset_versions("RES-TECH-EN")
    assert [v["n"] for v in vs["versions"]] == [2, 1] and vs["versions"][0]["auto"]   # what it said before is v2
    # now = v1.1 again; what it said before going back was never sent, so it has no number
    assert pick(vs["status"]) == {"count": 2, "latest": 2, "changed": True, "same_as": 1,
                                  "names": {"1": "1.1"}, "next": "1.1", "last_sent": 1}
    assert vs["versions"][0]["name"] == "" and vs["versions"][1]["name"] == "1.1"
    assert st.compare_versions("RES-TECH-EN", 1)["items"] == []


def test_going_back_brings_a_deleted_entry_back(data_file):
    st = Studio(data_file)
    st.commit_subset("RES-TECH-EN")
    sub = model.get_item(st.store.load()[0], "subset", "RES-TECH-EN")
    gone = str(sub["entries"][0])
    st.delete_entry(gone)
    assert gone in [str(x) for x in []] or st.restore_impact("RES-TECH-EN", 1)["back"]
    st.restore_version("RES-TECH-EN", 1)
    doc = st.store.load()[0]
    assert model.get_item(doc, "entry", gone) is not None and gone in model.get_item(doc, "subset", "RES-TECH-EN")["entries"]


def test_history_follows_a_renamed_subset_and_outlives_a_deleted_one(data_file):
    st = Studio(data_file)
    vid, _ = st.create_subset("RES-TECH-EN", None, "Copy")
    st.commit_subset(vid, "first")
    edit_subset(st, vid, lambda v: v.update(id="SUB-RENAMED"))
    assert st.subset_versions("SUB-RENAMED")["versions"][0]["note"] == "first"
    assert st.subset_versions(vid)["versions"] == []
    st.delete_subset("SUB-RENAMED")
    gone = st.subset_versions("SUB-RENAMED")
    assert gone["exists"] is False and gone["versions"][0]["note"] == "first"
    st.restore_version("SUB-RENAMED", 1)                                          # and it can come back
    assert any(v["id"] == "SUB-RENAMED" for v in st.state()["doc"]["subsets"])


def test_a_new_subset_never_takes_the_id_of_a_deleted_one_with_history(data_file):
    st = Studio(data_file)
    a, _ = st.create_subset(None, None, "A")
    st.commit_subset(a)
    st.delete_subset(a)
    b, _ = st.create_subset(None, None, "B")
    assert b != a and st.subset_versions(b)["versions"] == []


def test_versions_over_http(server):
    code, r = server.req("POST", "/api/subsets/RES-TECH-EN/versions", {"note": "sent"})
    assert code == 200 and r["made"]["n"] == 1 and r["status"]["changed"] is False
    code, r = server.req("PUT", "/api/subsets/RES-TECH-EN/versions/1", {"note": "sent to Acme's round 1"})
    assert code == 200 and r["versions"][0]["note"] == "sent to Acme's round 1"
    assert server.req("GET", "/api/subsets/RES-TECH-EN/versions/1/compare")[1]["items"] == []
    code, r = server.req("GET", "/api/subsets/RES-TECH-EN/versions/0/compare?to=1")     # what v1 holds
    assert code == 200 and r["to"] == 1 and {i["status"] for i in r["items"]} == {"added"}
    assert server.req("GET", "/api/subsets/RES-TECH-EN/versions/7/compare")[0] == 404
    assert server.req("GET", "/api/subsets/ALL/versions")[0] == 400
    code, r = server.req("POST", "/api/subsets/RES-TECH-EN/versions/1/render")
    assert code == 200 and r["ok"]
    code, png = server.req("GET", "/api/subsets/RES-TECH-EN/versions/1/page/1")
    assert code == 200
    code, r = server.req("GET", "/api/subsets/RES-TECH-EN/versions/1/restore")
    assert code == 200 and r["entries"] == []
    code, r = server.req("POST", "/api/subsets/RES-TECH-EN/versions/1/restore")
    assert code == 200 and r["subset_versions"]["RES-TECH-EN"]["latest"] == 1    # nothing changed: no extra version


# ---- ids, files and histories (review, 2026-12-24) ------------------------------
def rename(st: Studio, old: str, new: str) -> None:
    edit_subset(st, old, lambda v: v.update(id=new))


def notes(st: Studio, sid: str) -> list[str]:
    return [v["note"] for v in st.versions.all(sid)]


def test_ids_in_any_script_keep_their_own_history(data_file):
    """算法 and 后端 were both "_.json": one history for two subsets."""
    st = Studio(data_file)
    rename(st, "RES-TECH-EN", "算法")
    rename(st, "RES-TECH-ZH", "后端")
    st.commit_subset("算法", "from A")
    st.commit_subset("后端", "from B")
    assert (notes(st, "算法"), notes(st, "后端")) == (["from A"], ["from B"])
    assert (st.store.state_dir / "subsets" / "算法.json").is_file()
    builds = {st._safe(x) for x in ("算法", "后端", "_", "a/b", "a_b", "a b")}
    assert len(builds) == 6 and all(b.isascii() for b in builds)


def test_ids_no_file_can_be_called_still_get_files_of_their_own():
    from resume.versions import file_name
    ids = ["a/b", "a_b", "a:b", "CON", "con.x", "x.", "x", " x", "...", "é" * 300, "é" * 299, "算法 v2", "RES-TECH-EN"]
    names = [file_name(i) for i in ids]
    assert len({n.casefold() for n in names}) == len(ids)
    assert file_name("算法 v2") == "算法 v2" and file_name("RES-TECH-EN") == "RES-TECH-EN"
    assert all(not set(n) & set('<>:"/\\|?*') and len(n) < 100 and n == n.strip(" .") for n in names)


def old_shared_file(st: Studio) -> list[dict]:
    """What the window before 2026-12-24 left: two Chinese ids in one `_.json`."""
    from resume import versions
    doc, _ = st.store.load()
    out = []
    for n, (sid, note) in enumerate((("算法", "A1"), ("后端", "B1"), ("算法", "A2")), 1):
        sub = {**to_plain(model.get_item(doc, "subset", "RES-TECH-EN")), "id": sid, "headline": note}
        c = versions.content(doc, sub)
        out.append({"n": n, "hash": versions.digest(c), "at": f"2026-12-0{n}T10:00:00", "note": note, "sent": True, "content": c})
    d = st.store.state_dir / "subsets"
    d.mkdir(parents=True)
    (d / "_.json").write_text(json.dumps({"id": "算法", "versions": out}, ensure_ascii=False), encoding="utf-8")
    return out


def test_an_old_shared_history_goes_to_each_of_its_subsets(data_file):
    st = Studio(data_file)
    was = old_shared_file(st)
    assert st.versions.ids() == {"算法", "后端"}
    assert notes(st, "后端") == ["B1"] and notes(st, "算法") == ["A1", "A2"]
    assert [v["n"] for v in st.versions.all("算法")] == [1, 3]            # the numbers applications point at stay
    d = st.store.state_dir / "subsets"
    assert {p.name for p in d.glob("*.json")} == {"算法.json", "后端.json"}
    assert json.loads((d / "shared" / "_.json").read_text(encoding="utf-8"))["versions"] == was   # kept whole besides
    assert st.versions.get("后端", 1)["note"] == "A1"                     # pinned while the two shared a file
    assert st.versions.get("后端", 1)["content"]["subset"]["id"] == "后端"
    again = Studio(data_file)
    assert notes(again, "算法") == ["A1", "A2"] and notes(again, "_") == []


def test_a_split_cut_short_is_finished_and_repeats_nothing(data_file):
    st = Studio(data_file)
    was = old_shared_file(st)
    d = st.store.state_dir / "subsets"
    (d / "算法.json").write_text(json.dumps({"id": "算法", "versions": [was[0]]}, ensure_ascii=False), encoding="utf-8")
    assert notes(st, "算法") == ["A1", "A2"] and notes(st, "后端") == ["B1"]


def test_a_split_never_writes_over_a_damaged_history(data_file):
    st = Studio(data_file)
    old_shared_file(st)
    d = st.store.state_dir / "subsets"
    (d / "算法.json").write_text('{"id": "算法", "versions": [{"n": 1, "no', encoding="utf-8")
    before = (d / "算法.json").read_bytes()
    st.versions.all("算法")
    st.versions.all("后端")
    assert (d / "算法.json").read_bytes() == before and "A2" in (d / "_.json").read_text(encoding="utf-8")


def test_an_old_history_of_one_subset_moves_to_its_new_name(data_file):
    st = Studio(data_file)
    old_shared_file(st)
    d = st.store.state_dir / "subsets"
    data = json.loads((d / "_.json").read_text(encoding="utf-8"))
    data["versions"] = [v for v in data["versions"] if v["note"] != "B1"]
    (d / "_.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert notes(st, "算法") == ["A1", "A2"] and not (d / "_.json").exists() and not (d / "shared").exists()


def test_an_id_whose_versions_are_kept_is_refused(data_file):
    """Renamed onto a deleted subset's id, a subset replaced what that one had sent."""
    st = Studio(data_file)
    st.commit_subset("RES-TECH-EN", "sent for EN", sent=True)
    st.commit_subset("RES-TECH-ZH", "sent for ZH", sent=True)
    st.delete_subset("RES-TECH-ZH")
    for new in ("RES-TECH-ZH", "res-tech-zh"):
        with pytest.raises(ValueError):
            rename(st, "RES-TECH-EN", new)
    assert notes(st, "RES-TECH-ZH") == ["sent for ZH"] and notes(st, "RES-TECH-EN") == ["sent for EN"]
    with pytest.raises(ValueError):                                    # and the store itself never writes one over
        st.versions.rename("RES-TECH-EN", "RES-TECH-ZH")
    rename(st, "RES-TECH-EN", "Res-Tech-En")                           # its own id in other letters is no one else's
    assert notes(st, "Res-Tech-En") == ["sent for EN"]


def test_a_history_that_cannot_be_read_is_never_written_over(data_file):
    st = Studio(data_file)
    st.commit_subset("RES-TECH-EN", "first")
    p = st.store.state_dir / "subsets" / "RES-TECH-EN.json"
    p.write_text(p.read_text(encoding="utf-8")[:-20], encoding="utf-8")   # damaged
    st.commit_subset("RES-TECH-EN", "second")
    kept = list(p.parent.glob("RES-TECH-EN.json.unreadable-*"))
    assert len(kept) == 1 and "first" in kept[0].read_text(encoding="utf-8")


def test_a_renamed_section_takes_its_entries_and_versions_along(data_file):
    st = Studio(data_file)
    edit_subset(st, "RES-TECH-EN", lambda v: v.update(sections=["projects", "education"]))
    edit_subset(st, "RES-TECH-ZH", lambda v: v.update(hide_sections=["projects"]))
    st.commit_subset("RES-TECH-EN", sent=True)
    secs = to_plain(st.store.load()[0]["sections"])
    secs[2]["id"] = "work-I-did"
    st.update_item("sections", None, secs, None, {"projects": "work-I-did"})
    doc = to_plain(st.store.load()[0])
    assert [e["section"] for e in doc["entries"]][1:3] == ["work-I-did"] * 2
    assert next(v for v in doc["subsets"] if v["id"] == "RES-TECH-EN")["sections"] == ["work-I-did", "education"]
    assert next(v for v in doc["subsets"] if v["id"] == "RES-TECH-ZH")["hide_sections"] == ["work-I-did"]
    sec = model.build_view(doc, model.get_item(doc, "subset", "RES-TECH-EN"))["sections"][0]
    assert [e["id"] for e in sec["entries"]] == ["EXP-002", "EXP-003"] and sec["fit"]   # still held to the length range
    status = st.state()["subset_versions"]["RES-TECH-EN"]
    assert not status["changed"] and status["next"] == "1.1"                            # what was sent reads the same
    st.restore_version("RES-TECH-EN", 1)
    assert [s["id"] for s in to_plain(st.store.load()[0]["sections"])] == ["education", "experience", "work-I-did", "skills"]


def test_two_sections_change_ids_at_once(data_file):
    """One takes the id the other gives up in the same save."""
    st = Studio(data_file)
    st.commit_subset("RES-TECH-EN", sent=True)
    secs = to_plain(st.store.load()[0]["sections"])
    secs[0]["id"], secs[2]["id"] = "projects", "own"
    st.update_item("sections", None, secs, None, {"education": "projects", "projects": "own"})
    doc = to_plain(st.store.load()[0])
    assert [e["section"] for e in doc["entries"]][:3] == ["projects", "own", "own"]
    assert not st.state()["subset_versions"]["RES-TECH-EN"]["changed"]


def contacts_on(st: Studio, sid: str) -> list[str]:
    doc, _ = st.store.load()
    return [c["value"] for c in model.build_view(doc, model.get_item(doc, "subset", sid))["profile"]["contacts"]]


def edit_contacts(st: Studio, fn) -> None:
    p = to_plain(st.store.load()[0]["profile"])
    fn(p["contacts"])
    st.update_item("profile", None, p, None)


def test_a_hidden_contact_stays_hidden_under_a_new_label(data_file):
    st = Studio(data_file)
    phone = "+61 400 000 000"
    assert phone not in contacts_on(st, "RES-TECH-ZH")
    edit_contacts(st, lambda c: c[2].update(label="mobile"))
    assert phone not in contacts_on(st, "RES-TECH-ZH") and phone in contacts_on(st, "RES-TECH-EN")
    edit_contacts(st, lambda c: c[2].update(label=""))
    assert len(contacts_on(st, "RES-TECH-ZH")) == 2
    edit_contacts(st, lambda c: c[2].update(label="tel", value="+61 411 111 111"))      # both at once
    assert len(contacts_on(st, "RES-TECH-ZH")) == 2
    edit_contacts(st, lambda c: c[0].update(label="tel"))                              # a shown one takes the same label
    assert contacts_on(st, "RES-TECH-ZH") == ["alex@example.com", "github.com/alexchen"]
    edit_contacts(st, lambda c: c.append({"label": "tel", "value": "new"}))
    assert contacts_on(st, "RES-TECH-ZH") == ["alex@example.com", "github.com/alexchen", "new"]
    edit_contacts(st, lambda c: c.pop(0))
    assert contacts_on(st, "RES-TECH-ZH") == ["github.com/alexchen", "new"]


def test_two_contacts_without_a_label_hide_one_by_one(data_file):
    st = Studio(data_file)
    edit_contacts(st, lambda c: c.extend([{"label": "", "value": "one"}, {"label": "", "value": "two"}]))
    st.hide_contact("RES-TECH-EN", 3, "", True)
    assert contacts_on(st, "RES-TECH-EN")[-2:] == ["+61 400 000 000", "two"]
    assert contacts_on(st, "RES-TECH-ZH")[-2:] == ["one", "two"]
    st.hide_contact("RES-TECH-EN", 3, "", False)
    assert contacts_on(st, "RES-TECH-EN")[-2:] == ["one", "two"]
    assert "hide_contacts" not in model.get_item(st.store.load()[0], "subset", "RES-TECH-EN")


def test_going_back_to_an_older_profile_shows_no_hidden_contact(data_file):
    st = Studio(data_file)
    st.commit_subset("RES-TECH-EN")
    edit_contacts(st, lambda c: c[2].update(label="mobile"))
    st.restore_version("RES-TECH-EN", 1)                               # the label is "phone" again
    assert "+61 400 000 000" not in contacts_on(st, "RES-TECH-ZH")


def test_a_deleted_subset_and_entry_come_back_as_they_were(data_file):
    st = Studio(data_file)
    before = st.state()["doc"]
    st.commit_subset("RES-TECH-EN", "kept")
    st.delete_subset("RES-TECH-EN")
    st.put_back("subset", before["subsets"][1], 1)
    st.delete_entry("EXP-003")
    st.put_back("entry", before["entries"][2], 2, {"RES-TECH-EN": 2, "RES-TECH-ZH": 2})
    after = st.state()["doc"]
    assert after["entries"] == before["entries"] and after["subsets"] == before["subsets"]
    assert notes(st, "RES-TECH-EN") == ["kept"]
    with pytest.raises(ValueError):
        st.put_back("subset", before["subsets"][1], 1)


def test_the_first_entry_of_a_file_without_sections_is_on_a_resume(data_file):
    st = Studio(data_file)
    st.update_item("sections", None, [], None)
    eid, s = st.create_entry("projects")
    assert next(e for e in s["doc"]["entries"] if e["id"] == eid)["section"] in [x["id"] for x in s["doc"]["sections"]]


def test_exports_follow_an_absolute_folder(data_file, tmp_path):
    st = Studio(data_file)
    settings = to_plain(st.store.load()[0]["settings"])
    st.update_item("settings", None, {**settings, "export_dir": str(tmp_path / "far")}, None)
    assert st.export_dir() == tmp_path / "far"


def test_a_subset_deleted_while_its_preview_is_made_is_said_to_be_gone(data_file, monkeypatch):
    st = Studio(data_file)
    sub = st.state()["doc"]["subsets"][-1]
    at = len(st.state()["doc"]["subsets"]) - 1
    calls = []

    def vanished(*_):   # the build folder went with the subset
        calls.append(1)
        if len(calls) == 1:
            st.delete_subset(sub["id"])
        raise NotADirectoryError(267, "gone")

    monkeypatch.setattr(st, "_render_view", vanished)
    with pytest.raises(KeyError):
        st.render(sub["id"])
    assert len(calls) == 1
    # deleted and brought back meanwhile: made again
    st.put_back("subset", sub, at)
    calls.clear()

    def once(*_):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("gone")
        return {"ok": True}

    monkeypatch.setattr(st, "_render_view", once)
    assert st.render(sub["id"])["ok"]
