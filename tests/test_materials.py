"""The user's supporting documents (证明材料, autofill/materials.py, 2026-12-17): copies of the files careers sites ask
to upload, kept in the data folder by kind, each named for what it is."""
from __future__ import annotations

import json

import pytest

from autofill.materials import Materials


@pytest.fixture
def mats(tmp_path):
    return Materials(tmp_path / "resume-studio-data")


def scan(tmp_path, name: str, data: bytes = b"%PDF-1.4 a") -> str:
    p = tmp_path / "scans" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return str(p)


def test_a_document_is_a_copy_named_for_what_it_is(mats, tmp_path):
    src = scan(tmp_path, "15届蓝桥杯python省三.jpg", b"jpg")
    m = mats.add(src, kind="award", name="第十五届蓝桥杯 Python 省三等奖证书", date="2024-04")
    assert m["id"] == "M1" and m["ext"] == "jpg" and not m["missing"]
    kept = mats.path_of(m)
    assert kept == tmp_path / "resume-studio-data" / "materials" / "award" / "第十五届蓝桥杯 Python 省三等奖证书.jpg"
    assert kept.read_bytes() == b"jpg"
    (tmp_path / "scans" / "15届蓝桥杯python省三.jpg").unlink()    # the original going away changes nothing
    assert not mats.get("M1")["missing"]


def test_the_same_file_twice_is_one_document(mats, tmp_path):
    a = mats.add(scan(tmp_path, "a.pdf"), kind="transcript", name="成绩单")
    b = mats.add(scan(tmp_path, "copy of a.pdf"), kind="other", name="又一份")
    assert a["id"] == b["id"] and len(mats.items()) == 1


def test_documents_come_by_kind_newest_first(mats, tmp_path):
    mats.add(scan(tmp_path, "1.pdf", b"1"), kind="award", name="旧奖", date="2022-05")
    mats.add(scan(tmp_path, "2.pdf", b"2"), kind="award", name="新奖", date="2024-04")
    mats.add(scan(tmp_path, "3.jpg", b"3"), kind="photo", name="证件照")
    assert [m["name"] for m in mats.items()] == ["证件照", "新奖", "旧奖"]


def test_renaming_or_moving_a_document_moves_its_file(mats, tmp_path):
    m = mats.add(scan(tmp_path, "x.pdf"), kind="other", name="TOEFL")
    m = mats.set(m["id"], kind="language", name="托福成绩单 93 分")
    assert mats.path_of(m).name == "托福成绩单 93 分.pdf" and mats.path_of(m).parent.name == "language"
    assert not (mats.root / "other" / "TOEFL.pdf").exists()
    same = mats.set(m["id"], note="2025-02-22 考试")         # nothing about the file: it stays put
    assert mats.path_of(same) == mats.path_of(m)
    with pytest.raises(ValueError):
        mats.set(m["id"], name="  ")
    with pytest.raises(ValueError):
        mats.set(m["id"], date="2025年")


def test_removing_keeps_the_file_in_history(mats, tmp_path):
    m = mats.add(scan(tmp_path, "id.jpg", b"id"), kind="identity", name="身份证正反面")
    mats.remove(m["id"])
    assert mats.items() == []
    assert [p.read_bytes() for p in (mats.root.parent / "history" / "materials").iterdir()] == [b"id"]
    with pytest.raises(KeyError):
        mats.remove(m["id"])


def test_wrong_input_is_refused(mats, tmp_path):
    with pytest.raises(ValueError):
        mats.add(tmp_path / "nothing.pdf", kind="award")
    with pytest.raises(ValueError):
        mats.add(scan(tmp_path, "a.pdf"), kind="diploma")
    assert not mats.index.exists()


def test_the_ai_gets_paths_but_is_told_not_to_open_identity_documents(mats, tmp_path):
    mats.add(scan(tmp_path, "id.jpg", b"id"), kind="identity", name="身份证正反面")
    mats.add(scan(tmp_path, "p.jpg", b"p"), kind="photo", name="证件照（蓝底）")
    ai = {m["name"]: m for m in mats.for_ai()}
    assert ai["身份证正反面"]["sensitive"] and "never open" in ai["身份证正反面"]["sensitive"]
    assert "sensitive" not in ai["证件照（蓝底）"]
    assert ai["证件照（蓝底）"]["path"].endswith("证件照（蓝底）.jpg")


def test_an_empty_or_broken_index_is_an_empty_list(mats):
    assert mats.items() == []
    mats.root.mkdir(parents=True)
    mats.index.write_text("{not json", encoding="utf-8")
    assert mats.items() == []
    mats.index.write_text(json.dumps({"items": [{"id": "M9", "kind": "nonsense", "name": "x", "file": "gone.pdf"}]}), encoding="utf-8")
    [m] = mats.items()
    assert m["kind"] == "other" and m["missing"]


def test_two_of_one_name_removed_together_are_both_kept(mats, tmp_path):
    """Within one second the second one's place in the history was taken: 500, and it stayed on the list."""
    ids = [mats.add(scan(tmp_path, "a.pdf", data), kind=kind)["id"] for data, kind in ((b"1", "award"), (b"2", "photo"))]
    for mid in ids:
        mats.remove(mid)
    assert mats.items() == [] and len(list((mats.root.parent / "history" / "materials").iterdir())) == 2


def test_a_file_that_is_gone_keeps_no_other_out(server, tmp_path):
    good, gone = scan(tmp_path, "good.pdf"), str(tmp_path / "gone.pdf")
    st, r = server.req("POST", "/api/materials", {"paths": [gone, good], "kind": "award"})
    assert st == 200 and len(r["added"]) == 1 and [x["name"] for x in r["failed"]] == ["gone.pdf"]
    assert server.req("POST", "/api/materials", {"paths": [gone], "kind": "award"})[0] == 400


def test_the_window_adds_lists_and_opens_them(server, tmp_path):
    src = scan(tmp_path, "toefl.pdf")
    st, r = server.req("POST", "/api/materials", {"paths": [src], "kind": "language"})
    assert st == 200 and r["added"] == ["M1"] and r["items"][0]["kind"] == "language"
    assert [k["id"] for k in r["kinds"]][:2] == ["photo", "identity"]
    st, r = server.req("PUT", "/api/materials/M1", {"name": "托福成绩单", "date": "2025-02"})
    assert st == 200 and r["items"][0]["name"] == "托福成绩单"
    assert server.req("PUT", "/api/materials/M1", {"date": "soon"})[0] == 400
    assert server.req("POST", "/api/materials/M1/open", {})[0] == 200
    assert server.req("DELETE", "/api/materials/M9")[0] == 404
    assert server.req("DELETE", "/api/materials/M1")[1]["items"] == []
