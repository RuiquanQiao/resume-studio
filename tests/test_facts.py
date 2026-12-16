"""The user's applicant details (申请人信息, autofill/facts.py): structured facts about the user in their own terms,
one answer each for every careers site; which fact answers each field of a site is recorded with that site
(autofill/service.py `form_map`), never by taking the site's wording in as a field; the per-company relatives list,
sensitive answers kept from the AI, and the resume file a site holds as its attachment."""
from __future__ import annotations

import json

import pytest

from autofill import facts as facts_mod
from autofill.facts import Facts, apply_rule, norm

SITE_NOW = {"url": "https://www.linkedin.com/in/alex/", "basics": {"headline": "", "about": ""}, "items": [], "skills": []}


def test_a_sites_label_finds_its_field_however_it_is_worded(tmp_path):
    f = Facts(tmp_path)
    assert norm("请选择期望综合月薪（税前）*") == norm("期望综合月薪")
    assert f.find("婚恋情况")["id"] == "marital" and f.find("婚姻状况：")["id"] == "marital"
    assert f.find("请选择政治面貌")["id"] == "political"
    assert f.find("是否服从地域调配")["id"] == "relocate" and f.find("大学英语四级成绩")["id"] == "cet4"
    assert f.find("成绩") is None and f.find("分数") is None             # a bare column says nothing on its own
    assert f.match("姓名") == "name" and f.match("手机号码") == "phone" and f.match("是否有亲属在本公司工作？") == "relatives"
    for taken in ("姓名", "是否有亲属在本公司任职", "婚恋情况"):          # the resume's own, the relatives list, a known field
        with pytest.raises(ValueError):
            f.add(taken)


def test_a_field_of_the_users_own_has_a_clear_name_and_one_answer(tmp_path):
    f = Facts(tmp_path)
    a = f.add("大学英语专业四级成绩", group="education", example="e.g. 72")
    assert a["kind"] == "text" and a["value"] == "" and not a["preset"] and a["example"] == "e.g. 72"
    with pytest.raises(ValueError):
        f.add("大学英语专业四级成绩")                                      # one field per fact
    f.set(a["id"], value="72")
    assert Facts(tmp_path).find("大学英语专业四级成绩")["value"] == "72"   # kept on disk
    f.set("marital", alias="婚否状况")
    assert f.find("婚否状况")["id"] == "marital"
    with pytest.raises(ValueError):
        f.set("marital", value="不告诉你")                                # a preset's choice is one of its options
    f.set("marital", value="未婚")
    f.remove("marital")                                                   # a preset stays, without its answer
    assert f.find("婚姻状况")["value"] == ""
    f.remove(a["id"])
    assert f.find("大学英语专业四级成绩") is None
    assert f.add("可到岗日期")["kind"] == "date" and f.add("是否有驾驶证")["options"] == ["是", "否"]   # kind by its name


def test_relatives_are_answered_from_the_users_list_only_once_it_is_complete(tmp_path):
    f = Facts(tmp_path)
    assert f.answer("是否有亲属在本公司任职", company_id="c1")[0] == ""        # unknown: the user's to say
    f.set_relatives(entries=[{"company": "c2", "company_name": "某公司", "relation": "父亲", "name": "王某", "position": "工程师"}])
    assert f.answer("是否有亲属在本公司任职", company_id="c2")[0] == "是"
    assert f.answer("是否有亲属在本公司任职", company_id="c1")[0] == ""        # the list isn't said to be complete
    f.set_relatives(checked=True)
    assert f.answer("是否有亲属在本公司任职", company_id="c1")[0] == "否"
    assert f.answer("Relatives at the company", company_id="c1", lang="en")[0] == "No"


def test_a_sensitive_answer_never_reaches_the_ai(tmp_path):
    f = Facts(tmp_path)
    f.set("id_number", value="320102200001011234")
    f.set("political", value="共青团员")
    hidden = f.redact({"lines": ['[3] textbox "证件号码" = "320102200001011234"'], "n": 3})
    assert "320102200001011234" not in json.dumps(hidden, ensure_ascii=False) and "[hidden: ID number]" in hidden["lines"][0]
    said = {x["name"]: x["value"] for x in f.for_ai()}
    assert "3201" not in said["ID number"] and "--fact" in said["ID number"] and said["Political affiliation"] == "共青团员"


def test_a_sensitive_answer_never_reaches_the_ai(tmp_path):
    f = Facts(tmp_path)
    f.set("id_number", value="320102200001011234")
    f.set("political", value="共青团员")
    hidden = f.redact({"lines": ['[3] textbox "证件号码" = "320102200001011234"'], "n": 3})
    assert "320102200001011234" not in json.dumps(hidden, ensure_ascii=False) and "[hidden: ID number]" in hidden["lines"][0]
    said = {x["name"]: x["value"] for x in f.for_ai()}
    assert "3201" not in said["ID number"] and "--fact" in said["ID number"] and said["Political affiliation"] == "共青团员"


def test_a_rule_works_a_sites_question_out_from_the_users_own_answer():
    four = {"op": ">=", "than": "425", "yes": "是", "no": "否"}
    assert apply_rule("560", four) == "是" and apply_rule("410 分", four) == "否" and apply_rule("", four) == ""
    assert apply_rule("无", {"op": "filled", "yes": "有", "no": "无"}) == "无" and apply_rule("一篇 SCI", {"op": "filled"}) == "是"
    assert apply_rule("共青团员", {"as": {"共青团员": "中国共产主义青年团团员"}}) == "中国共产主义青年团团员"


def test_a_sites_fields_are_matched_to_the_users_facts_never_taken_in(server, data_file):
    """立讯精密, 2026-12-17: its 外语考试 table came in as fields of the user's called 英语考试, 成绩, 分数 and 听说能力,
    and its own questions (四级是否≥425分, 备注) as well. A read takes nothing in: each of the site's fields is
    matched to a fact (by wording, or recorded once for the site, with a rule where it asks another way), and what
    no fact answers is listed on the site's page."""
    now = {**SITE_NOW, "form": {"政治面貌": "", "婚恋情况": "", "外语考试（第1行）· 成绩": "", "大学生英语四级是否≥425分？": "",
                                "备注": "", "姓名": "Alex Chen"}, "attachment": ""}
    assert server.req("POST", "/api/autofill/linkedin/current", now)[0] == 200
    names = [x["name"] for x in server.req("GET", "/api/facts")[1]["fields"]]
    assert not [n for n in names if "成绩" == n or "备注" in n or "425" in n]              # nothing taken in
    ff = {x["label"]: x for x in server.req("GET", "/api/autofill/linkedin")[1]["form_fields"]}
    assert ff["婚恋情况"]["to"] == "marital" and ff["婚恋情况"]["how"] == "auto" and ff["婚恋情况"]["state"] == "unanswered"
    assert ff["姓名"]["to"] == "name" and ff["姓名"]["state"] == "ok"
    assert ff["备注"]["state"] == ff["大学生英语四级是否≥425分？"]["state"] == "unmatched"
    # the user answers once, in their own terms; the site's question is worked out from it
    server.req("PUT", "/api/facts/cet4", {"value": "560"})
    server.req("PUT", "/api/facts/political", {"value": "共青团员"})
    st, v = server.req("PUT", "/api/autofill/linkedin/form-map", {"label": "大学生英语四级是否≥425分？", "to": "cet4",
                                                                  "rule": {"op": ">=", "than": "425", "yes": "是", "no": "否"}})
    assert st == 200, v
    server.req("PUT", "/api/autofill/linkedin/form-map", {"label": "外语考试（第1行）· 成绩", "to": "cet4"})
    server.req("PUT", "/api/autofill/linkedin/form-map", {"label": "备注", "value": "无"})         # this site's own answer
    assert server.req("PUT", "/api/autofill/linkedin/form-map", {"label": "备注", "to": "nope"})[0] == 400
    v = server.req("GET", "/api/autofill/linkedin")[1]
    ff = {x["label"]: x for x in v["form_fields"]}
    assert ff["大学生英语四级是否≥425分？"]["value"] == "是" and ff["外语考试（第1行）· 成绩"]["value"] == "560" and ff["备注"]["value"] == "无"
    form = {p["item"]: p["fields"][0]["to"] for p in v["pending"] if p["section"] == "form"}
    assert form == {"政治面貌": "共青团员", "大学生英语四级是否≥425分？": "是", "外语考试（第1行）· 成绩": "560", "备注": "无"}
    server.req("PUT", "/api/facts/cet4", {"value": "410"})                                     # the score changes: so does the answer
    assert {x["label"]: x["value"] for x in server.req("GET", "/api/autofill/linkedin")[1]["form_fields"]}["大学生英语四级是否≥425分？"] == "否"
    server.req("PUT", "/api/autofill/linkedin/form-map", {"label": "备注", "auto": True})        # forgotten: by wording again
    assert {x["label"]: x["state"] for x in server.req("GET", "/api/autofill/linkedin")[1]["form_fields"]}["备注"] == "unmatched"
    # pushed and reported: the site's own wording of the same answer on the next read is no change
    assert server.req("PUT", "/api/autofill/linkedin/local", {"op": "revert", "change": "form.政治面貌"})[0] == 400
    assert server.req("POST", "/api/autofill/linkedin/report", {"id": "form.政治面貌", "state": "done"})[0] == 200
    server.req("POST", "/api/autofill/linkedin/current", {**now, "form": {**now["form"], "政治面貌": "中国共产主义青年团团员"}})
    v = server.req("GET", "/api/autofill/linkedin")[1]
    assert "form.政治面貌" not in {p["id"] for p in v["pending"]}


def test_the_ai_records_a_match_once_and_adds_only_a_clearly_named_fact(server, data_file):
    """`browser.py map` / `fact` / `facts`, as the in-app AI runs them from the site's chat."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    def cli(*args):
        env = {**os.environ, "RESUME_STUDIO_CHAT": chat}
        p = subprocess.run([sys.executable, str(Path(__file__).parents[1] / "scripts" / "browser.py"), "--data", str(data_file), *args],
                           capture_output=True, timeout=120, env=env)
        return (p.stdout + p.stderr).decode("utf-8", errors="replace")

    cache = data_file.parent / "resume-studio-data" / ".cache"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "server.json").write_text(json.dumps({"url": server.url}), encoding="utf-8")   # where the window listens
    server.req("POST", "/api/autofill/linkedin/current", {**SITE_NOW, "form": {"英语听说": "", "是否有论文": ""}})
    chat = server.inst.chats.store.create(title="t", site="linkedin")["id"]
    assert "saved" in cli("map", "是否有论文", "--to", "publications", "--if", "filled", "--yes", "是", "--no", "否")
    assert "saved" in cli("map", "英语听说", "--to", "English listening and speaking")
    assert "无" in cli("fact", "publications", "--value", "无")
    ff = {x["label"]: x for x in server.req("GET", "/api/autofill/linkedin")[1]["form_fields"]}
    assert ff["是否有论文"]["value"] == "否" and ff["英语听说"]["to"] == "english_speaking" and ff["英语听说"]["how"] == "set"
    assert "added" in cli("fact", "驾驶证类型", "--new", "--group", "other")
    assert "驾驶证类型" in [x["name"] for x in server.req("GET", "/api/facts")[1]["fields"]]
    listed = cli("facts")
    assert "[cet4]" in listed and "“是否有论文”: → [publications]" in listed
    assert "no field" in cli("map", "英语听说", "--to", "成绩")


def test_answers_taken_in_by_an_older_version_move_to_their_site(server, data_file):
    fill = server.inst.fill
    server.req("POST", "/api/autofill/linkedin/current", {**SITE_NOW, "form": {"大学生英语四级是否≥425分？": "", "成绩": ""}})
    raw = fill.facts._raw()
    raw["fields"] = [*(raw.get("fields") or []),
                     {"id": "c1", "name": "大学生英语四级是否≥425分？", "value": "是", "seen_on": ["linkedin"]},
                     {"id": "c2", "name": "成绩", "value": "", "seen_on": ["linkedin"]},
                     {"id": "c3", "name": "驾驶证类型", "value": "C1"}]          # the user's own: stays
    raw.pop("migrated", None)
    fill.facts._write(raw)
    fill.migrate_taken_in()
    names = [x["name"] for x in fill.facts.fields() if not x["preset"]]
    assert names == ["驾驶证类型"]
    ff = {x["label"]: x for x in fill.form_fields(fill.site("linkedin"))}
    assert ff["大学生英语四级是否≥425分？"]["how"] == "site" and ff["大学生英语四级是否≥425分？"]["value"] == "是"


def test_the_resume_file_goes_up_where_the_site_holds_none_and_again_once_the_resume_changed(server, data_file):
    v = server.req("GET", "/api/autofill/linkedin")[1]
    server.req("POST", "/api/autofill/linkedin/current", SITE_NOW)
    v = server.req("GET", "/api/autofill/linkedin")[1]
    assert not [p for p in v["pending"] if p["section"] == "attachment"]          # no attachment slot read: nothing
    server.req("POST", "/api/autofill/linkedin/current", {**SITE_NOW, "attachment": ""})
    v = server.req("GET", "/api/autofill/linkedin")[1]
    att = next(p for p in v["pending"] if p["section"] == "attachment")
    assert att["op"] == "add" and att["checked"] and att["fields"][0]["to"].endswith(".pdf") and att["via"] == "ai"
    assert server.req("POST", "/api/autofill/linkedin/report", {"id": "attachment", "state": "done"})[0] == 200
    v = server.req("GET", "/api/autofill/linkedin")[1]
    assert not [p for p in v["pending"] if p["section"] == "attachment"] and v["base"]["attachment"] == att["fields"][0]["to"]
    # the resume changes: the file on the site is out of date
    from core.store import YamlStore
    store = YamlStore(data_file)
    doc, _ = store.load()
    doc["entries"][0]["title"] = {"en": "A title that changed", "zh": "改过的标题"}
    store.save(doc)
    v = server.req("GET", "/api/autofill/linkedin")[1]
    assert next(p for p in v["pending"] if p["section"] == "attachment")["op"] == "update"


def test_a_file_the_user_attached_themselves_is_offered_unticked(server, data_file):
    server.req("POST", "/api/autofill/linkedin/current", {**SITE_NOW, "attachment": "my-own-cv.pdf"})
    v = server.req("GET", "/api/autofill/linkedin")[1]
    att = next(p for p in v["pending"] if p["section"] == "attachment")
    assert att["op"] == "update" and att["checked"] is False and att["fields"][0]["from"] == "my-own-cv.pdf"


def test_presets_cover_what_careers_sites_ask_most():
    for label in ("政治面貌", "民族", "婚姻状况", "证件号码", "籍贯", "户口所在地", "紧急联系人", "期望薪资", "招聘信息来源",
                  "大学英语四级成绩", "雅思总分", "是否服从地域调配", "是否服从岗位调配", "期望工作地", "特长爱好", "论文与专利"):
        assert any(label in p["aliases"] for p in facts_mod.PRESETS.values()), label
    # every preset's name says what it holds on its own: never a bare column
    for p in facts_mod.PRESETS.values():
        assert p["name"].lower() not in ("score", "result", "type", "level", "notes"), p["name"]


def test_fields_sit_in_groups_by_what_they_are_about(tmp_path):
    f = Facts(tmp_path)
    assert f.find("政治面貌")["group"] == "basic" and f.find("证件号码")["group"] == "identity" and f.find("雅思")["group"] == "education"
    assert f.add("班级排名（本科）")["group"] == "education"
    assert f.add("意向岗位")["group"] == "intent"
    assert f.add("宗教信仰")["group"] == "basic"
    moved = f.set(f.find("意向岗位")["id"], group="other")
    assert Facts(tmp_path).find("意向岗位")["group"] == "other" == moved["group"]
    f.set("salary", group="other")                                     # a preset moves too, and comes back
    assert f.find("期望薪资")["group"] == "other"
    f.set("salary", group="intent")
    assert f.find("期望薪资")["group"] == "intent"


def test_a_field_answered_per_company_takes_each_companys_own_answer(tmp_path):
    f = Facts(tmp_path)
    f.set("cities", per_company=True)
    f.set_company("c1", "cities", "深圳")
    assert f.answer("意向城市", company_id="c1")[0] == "深圳"
    assert f.answer("意向城市", company_id="c2")[0] == ""              # unanswered there: the user's to give
    assert {x["id"]: x["value"] for x in f.for_ai("c1")}["cities"] == "深圳"
    f.set_company("c1", "cities", "")
    assert f.by_company() == {}


def test_a_per_company_answer_is_kept_on_that_company_only(server, data_file):
    st, r = server.req("POST", "/api/facts", {"name": "意向岗位", "group": "intent"})
    fid = r["id"]
    assert server.req("PUT", f"/api/facts/{fid}", {"per_company": True})[1]["fields"]
    st, v = server.req("PUT", "/api/facts-company/c9", {"field": fid, "value": "算法工程师"})
    assert st == 200 and v["by_company"] == {"c9": {fid: "算法工程师"}}
    assert server.req("PUT", "/api/facts-company/c9", {"field": "nope", "value": "x"})[0] == 404


def test_what_the_resume_says_is_worked_out(tmp_path):
    """立讯精密's 个人基本信息, 2026-12-17: 最高学历, 毕业院校, 毕业时间, 是否2027届应届毕业生, 移动电话, 通信地址 and
    紧急联系人方式 come from the resume or a field that already holds them."""
    f = Facts(tmp_path)
    doc = {"profile": {"name": {"zh": "张三"}, "contacts": [{"label": "phone", "value": {"zh": "+86 138 0000 0000"}}]},
           "sections": [{"id": "education", "kind": "education"}],
           "entries": [{"section": "education", "title": {"zh": "地理信息科学 学士"}, "subtitle": {"zh": "某某大学（双一流）"}, "end": "2025-06"},
                       {"section": "education", "title": {"zh": "计算机硕士"}, "subtitle": {"zh": "某国立大学（QS 前 30）"}, "end": "2027-06"}]}
    got = {label: f.answer(label, doc=doc)[0] for label in ("最高学历", "毕业院校", "毕业时间", "是否2027届应届毕业生", "是否2026届应届毕业生", "移动电话")}
    assert got == {"最高学历": "硕士", "毕业院校": "某国立大学", "毕业时间": "2027-06", "是否2027届应届毕业生": "是",
                   "是否2026届应届毕业生": "否", "移动电话": "+86 138 0000 0000"}
    assert f.find("通信地址")["id"] == "address" and f.find("紧急联系人方式")["id"] == "emergency_phone"


def test_a_field_can_change_its_kind(tmp_path):
    f = Facts(tmp_path)
    x = f.add("驾驶证类型")
    assert x["kind"] == "text"
    assert f.set(x["id"], kind="choice", options=["C1", "C2"])["kind"] == "choice"
