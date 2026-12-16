"""The user's applicant details (个人信息, autofill/facts.py): one answer per field for every careers site, fields a site
asks that nothing knew are taken in, the per-company relatives list, sensitive answers kept from the AI, and the
resume file a site holds as its attachment."""
from __future__ import annotations

import json

from autofill import facts as facts_mod
from autofill.facts import Facts, norm

SITE_NOW = {"url": "https://www.linkedin.com/in/alex/", "basics": {"headline": "", "about": ""}, "items": [], "skills": []}


def test_a_sites_label_finds_its_field_however_it_is_worded(tmp_path):
    f = Facts(tmp_path)
    assert norm("请选择期望综合月薪（税前）*") == norm("期望综合月薪")
    assert f.find("婚恋情况")["id"] == "marital" and f.find("婚姻状况：")["id"] == "marital"
    assert f.find("请选择政治面貌")["id"] == "political"
    assert f.find("班级排名") is None
    # the resume's own name, phone and e-mail, and relatives (asked per company), are never kept here
    assert f.absorb("姓名", "s1") is None and f.absorb("手机号码", "s1") is None
    assert f.absorb("是否有亲属在本公司任职", "s1") is None
    assert f.derived("电子邮箱") == "email"


def test_a_field_nothing_knew_is_taken_in_once_and_answered_once(tmp_path):
    f = Facts(tmp_path)
    a = f.absorb("班级排名（南京信息工程大学）", "co-a", options=["前5%", "前10%"])
    assert a["kind"] == "choice" and a["value"] == "" and a["seen_on"] == ["co-a"]
    b = f.absorb("班级排名（南京信息工程大学）", "co-b")              # another site asks the same: one field
    assert b["id"] == a["id"] and b["seen_on"] == ["co-a", "co-b"]
    f.set(a["id"], value="前10%")
    assert Facts(tmp_path).find("班级排名（南京信息工程大学）")["value"] == "前10%"   # kept on disk
    f.set("marital", alias="婚否状况")
    assert f.find("婚否状况")["id"] == "marital"
    try:
        f.set("marital", value="不告诉你")
        raise AssertionError("a preset's choice must be one of its options")
    except ValueError:
        pass
    f.set("marital", value="未婚")
    f.remove("marital")                                             # a preset stays, without its answer
    assert f.find("婚姻状况")["value"] == ""
    f.remove(a["id"])
    assert f.find("班级排名（南京信息工程大学）") is None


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


def test_a_read_takes_new_fields_in_and_a_push_fills_the_answered_ones(server, data_file):
    """The site's personal part comes in as `form`: what nothing knew is taken in for the user; an answered field the
    site holds differently waits to go up; reported done, it no longer does, and the site's own wording of the same
    answer on the next read is no change."""
    now = {**SITE_NOW, "form": {"政治面貌": "", "婚恋情况": "", "班级排名": "", "姓名": "Alex Chen"}, "attachment": ""}
    st, r = server.req("POST", "/api/autofill/linkedin/current", now)
    assert st == 200, r
    facts = server.req("GET", "/api/facts")[1]
    names = [x["name"] for x in facts["fields"]]
    assert "班级排名" in names and "姓名" not in names and "婚恋情况" not in names   # 婚恋情况 is 婚姻状况
    took = next(x for x in facts["fields"] if x["name"] == "班级排名")
    assert took["seen_on"] == ["linkedin"] and not took["preset"]
    v = server.req("GET", "/api/autofill/linkedin")[1]
    assert not [p for p in v["pending"] if p["section"] == "form"]              # nothing answered yet
    server.req("PUT", "/api/facts/political", {"value": "共青团员"})
    server.req("PUT", "/api/facts/marital", {"value": "未婚"})
    assert server.req("PUT", "/api/facts/marital", {"value": "单身狗"})[0] == 400
    v = server.req("GET", "/api/autofill/linkedin")[1]
    form = {p["item"]: p for p in v["pending"] if p["section"] == "form"}
    assert set(form) == {"政治面貌", "婚恋情况"} and form["婚恋情况"]["fields"][0]["to"] == "未婚"
    assert all(p["via"] == "ai" for p in form.values())
    assert server.req("PUT", "/api/autofill/linkedin/local", {"op": "revert", "change": "form.政治面貌"})[0] == 400
    assert server.req("POST", "/api/autofill/linkedin/report", {"id": "form.政治面貌", "state": "done"})[0] == 200
    v = server.req("GET", "/api/autofill/linkedin")[1]
    assert "form.政治面貌" not in {p["id"] for p in v["pending"]} and v["base"]["form"]["政治面貌"] == "共青团员"
    # the site shows the answer pushed in its own words: the same answer, never pushed again
    server.req("POST", "/api/autofill/linkedin/current", {**now, "form": {**now["form"], "政治面貌": "中国共产主义青年团团员"}})
    v = server.req("GET", "/api/autofill/linkedin")[1]
    assert "form.政治面貌" not in {p["id"] for p in v["pending"]}
    # a field of the user's own, and the relatives list
    st, r = server.req("POST", "/api/facts", {"name": "英语等级", "kind": "choice", "options": ["CET-4", "CET-6"]})
    assert st == 200 and any(x["name"] == "英语等级" for x in r["fields"])
    assert server.req("POST", "/api/facts", {"name": "婚恋情况"})[0] == 409
    st, r = server.req("PUT", "/api/facts-relatives", {"checked": True, "entries": []})
    assert st == 200 and r["relatives"]["checked"] is True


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
    for label in ("政治面貌", "民族", "婚姻状况", "证件号码", "籍贯", "户口所在地", "紧急联系人", "期望薪资", "招聘信息来源"):
        assert any(label in p["aliases"] for p in facts_mod.PRESETS.values()), label


def test_fields_sit_in_groups_by_what_they_are_about_never_by_where_they_came_from(tmp_path):
    f = Facts(tmp_path)
    assert f.find("政治面貌")["group"] == "basic" and f.find("证件号码")["group"] == "identity"
    assert f.absorb("班级排名（某大学）", "s")["group"] == "education"   # taken in from a site: grouped like any other
    assert f.absorb("意向城市", "s")["group"] == "intent"
    assert f.absorb("兴趣爱好", "s")["group"] == "other"
    moved = f.set(f.find("兴趣爱好")["id"], group="basic")
    assert Facts(tmp_path).find("兴趣爱好")["group"] == "basic" == moved["group"]
    f.set("salary", group="other")                                     # a preset moves too, and comes back
    assert f.find("期望薪资")["group"] == "other"
    f.set("salary", group="intent")
    assert f.find("期望薪资")["group"] == "intent"


def test_a_field_answered_per_company_takes_each_companys_own_answer(tmp_path):
    f = Facts(tmp_path)
    city = f.absorb("意向城市", "s")
    f.set(city["id"], per_company=True)
    f.set_company("c1", city["id"], "深圳")
    assert f.answer("意向城市", company_id="c1")[0] == "深圳"
    assert f.answer("意向城市", company_id="c2")[0] == ""              # unanswered there: the user's to give
    assert {x["name"]: x["value"] for x in f.for_ai("c1")}["意向城市"] == "深圳"
    f.set_company("c1", city["id"], "")
    assert f.by_company() == {}


def test_the_ai_saves_a_per_company_answer_on_that_company_only(server, data_file):
    st, r = server.req("POST", "/api/facts", {"name": "是否接受调剂", "group": "intent"})
    fid = r["id"]
    assert server.req("PUT", f"/api/facts/{fid}", {"per_company": True})[1]["fields"]
    st, v = server.req("PUT", "/api/facts-company/c9", {"field": fid, "value": "是"})
    assert st == 200 and v["by_company"] == {"c9": {fid: "是"}}
    assert server.req("PUT", "/api/facts-company/c9", {"field": "nope", "value": "x"})[0] == 404


def test_what_the_resume_says_is_worked_out_never_taken_in_as_a_question(tmp_path):
    """立讯精密's 个人基本信息, 2026-12-17: 最高学历, 毕业院校, 毕业时间, 是否2027届应届毕业生, 移动电话, 通信地址 and
    紧急联系人方式 were taken in as new questions for the user, though the resume or a field already answers each;
    照片 (a file) was taken in as a field."""
    f = Facts(tmp_path)
    doc = {"profile": {"name": {"zh": "张三"}, "contacts": [{"label": "phone", "value": {"zh": "+86 138 0000 0000"}}]},
           "sections": [{"id": "education", "kind": "education"}],
           "entries": [{"section": "education", "title": {"zh": "地理信息科学 学士"}, "subtitle": {"zh": "某某大学（双一流）"}, "end": "2025-06"},
                       {"section": "education", "title": {"zh": "计算机硕士"}, "subtitle": {"zh": "某国立大学（QS 前 30）"}, "end": "2027-06"}]}
    got = {label: f.answer(label, doc=doc)[0] for label in ("最高学历", "毕业院校", "毕业时间", "是否2027届应届毕业生", "是否2026届应届毕业生", "移动电话")}
    assert got == {"最高学历": "硕士", "毕业院校": "某国立大学", "毕业时间": "2027-06", "是否2027届应届毕业生": "是",
                   "是否2026届应届毕业生": "否", "移动电话": "+86 138 0000 0000"}
    for label in ("最高学历", "毕业院校", "毕业时间", "是否2027届应届毕业生", "移动电话", "照片", "上传证件照"):
        assert f.absorb(label, "s") is None, label
    assert f.find("通信地址")["id"] == "address" and f.find("紧急联系人方式")["id"] == "emergency_phone"
    assert f.absorb("是否服从岗位调配", "s")["group"] == "intent"
    assert f.absorb("期望工作地", "s")["per_company"] is True          # differs by company from the start


def test_a_field_taken_in_before_its_wording_was_known_is_not_shown_twice(tmp_path):
    import json as _json
    (tmp_path / "facts.json").write_text(_json.dumps({"fields": [
        {"id": "c1", "name": "移动电话", "value": ""}, {"id": "c2", "name": "通信地址", "value": ""},
        {"id": "c3", "name": "照片", "value": ""}, {"id": "c4", "name": "特长爱好", "value": ""}]}, ensure_ascii=False), encoding="utf-8")
    names = [x["name"] for x in Facts(tmp_path).fields() if not x["preset"]]
    assert names == ["特长爱好"]


def test_a_field_taken_in_gets_the_kind_its_wording_says(tmp_path):
    """2026-12-17: every field a site brought in was plain text, though 是否服从岗位调配 is yes/no and a date is a date."""
    f = Facts(tmp_path)
    assert (lambda x: (x["kind"], x["options"]))(f.absorb("是否服从岗位调配", "s")) == ("choice", ["是", "否"])
    assert f.absorb("可到岗日期", "s")["kind"] == "date"
    assert f.absorb("特长爱好", "s")["kind"] == "text"
    assert (lambda x: (x["kind"], x["options"]))(f.absorb("学位类型", "s", options=["学术", "专业"])) == ("choice", ["学术", "专业"])
    x = f.set(f.find("特长爱好")["id"], kind="date")   # the user can change it
    assert x["kind"] == "date"
