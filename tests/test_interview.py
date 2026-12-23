"""Interview preparation (docs/INTERVIEW.md): the question bank per application, the entries' own questions, Claude's
command and the chat's buttons."""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

from conftest import ROOT
from interview.store import GENERAL, Interviews, add, count, edit, node, remove

IV_PY = ROOT / "scripts" / "interviews.py"


def cli(data_file, *args, stdin: str = "") -> tuple[int, str]:
    p = subprocess.run([sys.executable, str(IV_PY), "--data", str(data_file), *args], input=stdin.encode("utf-8"),
                       capture_output=True, timeout=60)
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", errors="replace")


def test_a_list_of_questions_is_changed_by_path():
    qs: list = []
    assert add(qs, [{"cat": "tech", "q": "什么是索引？", "a": "", "follow_ups": [{"q": "为什么是 B+ 树？", "a": "层数少。"}]}], cats=True) == 1
    assert qs[0] == {"cat": "tech", "q": "什么是索引？", "a": "", "follow_ups": [{"q": "为什么是 B+ 树？", "a": "层数少。"}]}
    add(qs, [{"q": "范围查询呢？"}], [0, 0], cats=True)                  # a follow-up of a follow-up: no category
    assert node(qs, "0.0.0") == {"q": "范围查询呢？", "a": ""} and count(qs) == 3
    edit(qs, [0], {"status": "weak", "a": "加快查找的结构。"}, cats=True)
    assert qs[0]["status"] == "weak" and qs[0]["a"] == "加快查找的结构。"
    edit(qs, [0], {"status": "todo"}, cats=True)
    assert "status" not in qs[0]                                         # not prepared: the default, never written
    remove(qs, [0, 0, 0])
    assert "follow_ups" not in qs[0]["follow_ups"][0]                    # the last follow-up gone: no empty list left
    with pytest.raises(ValueError):
        add(qs, [{"cat": "trivia", "q": "?"}], cats=True)                 # categories are a fixed list
    with pytest.raises(ValueError):
        edit(qs, [0], {"status": "great"}, cats=True)
    with pytest.raises(KeyError):
        node(qs, [5])
    with pytest.raises(ValueError):
        node(qs, "x")
    entry_qs: list = []
    add(entry_qs, [{"cat": "tech", "q": "为什么拆成多阶段？"}], cats=False)   # an entry's questions carry no category
    assert entry_qs == [{"q": "为什么拆成多阶段？", "a": ""}]


def test_an_application_has_one_interview_and_the_general_one_always_stays(tmp_path):
    ivs = Interviews(tmp_path / "resume-studio-data")
    assert [x["id"] for x in ivs.all()] == [GENERAL]                      # there before anything is written
    iv, made = ivs.open_for("A3")
    assert made and iv["id"] == "I1"
    again, made = ivs.open_for("A3")
    assert not made and again["id"] == "I1"
    assert ivs.get("A3")["id"] == "I1"                                    # its application's id finds it too
    ivs.add("I1", [{"cat": "company", "q": "为什么选择我们？"}])
    ivs.add(GENERAL, [{"cat": "intro", "q": "请做一个自我介绍。"}])
    with pytest.raises(ValueError):
        ivs.delete(GENERAL)
    ivs.delete("I1")
    assert ivs.open_for("A3")[0]["id"] == "I2"                            # ids are never reused
    assert Interviews(tmp_path / "resume-studio-data").get(GENERAL)["questions"][0]["q"] == "请做一个自我介绍。"


def test_claude_writes_interviews_with_its_command(data_file):
    code, out = cli(data_file, "list")
    assert code == 0 and out.startswith("G  general preparation")
    qs = [{"cat": "tech", "q": "讲讲 RAG 的流程", "a": "检索、拼接、生成。", "follow_ups": [{"q": "召回不准怎么办？", "a": ""}]},
          {"cat": "reverse", "q": "团队现在最大的挑战是什么？", "a": ""}]
    code, out = cli(data_file, "add", "G", "--stdin", stdin=json.dumps(qs, ensure_ascii=False))
    assert code == 0 and "added 2" in out
    code, out = cli(data_file, "answer", "G", "0.0", "--stdin", stdin="补充重排序模型。")
    assert code == 0
    code, out = cli(data_file, "answer", "G", "0", "--stdin", stdin="覆盖用户的回答")
    assert code != 0 and "already" in out                                 # the user's answers are kept as they are
    code, out = cli(data_file, "follow", "G", "1", "--stdin", stdin='[{"q": "这个挑战你们打算怎么解决？"}]')
    assert code == 0
    code, out = cli(data_file, "show", "G")
    assert "0. (tech) 讲讲 RAG 的流程" in out and "0.0. 召回不准怎么办？" in out and "A: 补充重排序模型。" in out
    assert "1.0. 这个挑战你们打算怎么解决？" in out
    code, out = cli(data_file, "add", "G", "--stdin", stdin='[{"cat": "trivia", "q": "?"}]')
    assert code != 0 and "intro, tech, behavior, company, reverse" in out
    code, out = cli(data_file, "show", "I9")
    assert code != 0


def application(server, jd="Python, RAG, 负责大模型应用开发"):
    h = server.inst.hunt
    c = h.add_company({"name": "星河科技"})
    return h.add_application(c["id"], {"role": "AI 应用工程师", "jd": jd})


def test_the_window_opens_an_interview_for_an_application_and_edits_its_questions(server):
    a = application(server)
    code, r = server.req("POST", "/api/interviews", {"app": a["id"]})
    assert code == 200 and r["made"]
    iv = next(x for x in r["interviews"] if x["id"] == r["id"])
    assert iv["info"]["company"] == "星河科技" and iv["info"]["role"] == "AI 应用工程师" and "RAG" in iv["info"]["jd"]
    assert server.req("POST", "/api/interviews", {"app": a["id"]})[1]["made"] is False
    assert server.req("POST", "/api/interviews", {"app": "A99"})[0] == 404
    iid = r["id"]
    code, r = server.req("POST", f"/api/interviews/{iid}/questions", {"cat": "intro", "q": ""})
    assert code == 200
    assert server.req("PUT", f"/api/interviews/{iid}/questions", {"path": [0], "q": "请做一个一分钟的自我介绍。"})[0] == 200
    assert server.req("PUT", f"/api/interviews/{iid}/questions", {"path": [0], "status": "ready"})[0] == 200
    server.req("POST", f"/api/interviews/{iid}/questions", {"path": [0], "q": "为什么转向 AI？"})
    q = next(x for x in server.req("GET", "/api/interviews")[1]["interviews"] if x["id"] == iid)["questions"][0]
    assert q == {"cat": "intro", "q": "请做一个一分钟的自我介绍。", "a": "", "status": "ready", "follow_ups": [{"q": "为什么转向 AI？", "a": ""}]}
    assert server.req("PUT", f"/api/interviews/{iid}/questions", {"path": [3], "a": "x"})[0] == 404
    assert server.req("POST", f"/api/interviews/{iid}/questions", {"cat": "nope", "q": "x"})[0] == 400

    # the application gone: the interview stays, and says so
    server.inst.hunt.delete_application(a["id"])
    iv = next(x for x in server.req("GET", "/api/interviews")[1]["interviews"] if x["id"] == iid)
    assert iv["info"] == {"gone": True} and len(iv["questions"]) == 1
    assert server.req("DELETE", f"/api/interviews/{iid}")[0] == 200
    assert server.req("DELETE", f"/api/interviews/{GENERAL}")[0] == 400


def test_an_entrys_questions_are_changed_one_at_a_time_in_the_resume(server, data_file):
    url = "/api/entries/EXP-002/questions"
    code, s = server.req("POST", url, {"q": "为什么拆成多阶段？"})
    assert code == 200
    e = next(x for x in s["doc"]["entries"] if x["id"] == "EXP-002")
    assert e["interview"][-1] == {"q": "为什么拆成多阶段？", "a": ""}
    n = len(e["interview"]) - 1
    code, s = server.req("PUT", url, {"path": [n], "a": "一个 prompt 会跑偏。", "status": "weak"})
    e = next(x for x in s["doc"]["entries"] if x["id"] == "EXP-002")
    assert e["interview"][n]["status"] == "weak" and e["interview"][n]["a"] == "一个 prompt 会跑偏。"
    assert "status: weak" in data_file.read_text(encoding="utf-8")
    assert server.req("PUT", url, {"path": [n], "cat": "tech", "q": "改"})[1]["doc"]   # a category means nothing here: ignored
    code, s = server.req("POST", url + "/remove", {"path": [n]})
    assert "为什么拆成多阶段？" not in data_file.read_text(encoding="utf-8")
    assert server.req("PUT", "/api/entries/NOPE/questions", {"path": [0], "a": "x"})[0] == 404


def test_the_buttons_tell_claude_which_interview_and_how_to_write_it(server, data_file):
    a = application(server)
    iid = server.req("POST", "/api/interviews", {"app": a["id"]})[1]["id"]
    cid = server.req("POST", "/api/chats")[1]["id"]
    send = lambda **b: server.req("POST", f"/api/chats/{cid}/send", {"subset_id": "ALL", **b})  # noqa: E731

    code, r = send(action="iv_predict", interview_id=iid, text="侧重 RAG")
    assert code == 200
    assert "interviews.py" in r["text"] and f"add {iid} --stdin" in r["text"] and "星河科技" in r["text"]
    assert f"show {a['id']}" in r["text"] and "侧重 RAG" in r["text"] and "`interview`" in r["text"]
    server.wait_idle(cid)
    chats = server.req("GET", "/api/chats")[1]["chats"]
    assert any("星河科技 / AI 应用工程师" in (c.get("title") or "") for c in chats)   # named for what it does

    code, _ = server.req("POST", f"/api/interviews/{iid}/questions", {"cat": "tech", "q": "讲讲 RAG"})
    code, r = send(action="iv_answer", interview_id=iid, path=[0])
    assert code == 200 and f"answer {iid} 0 --stdin" in r["text"] and "讲讲 RAG" in r["text"]
    server.wait_idle(cid)
    code, r = send(action="iv_probe", interview_id=iid, path=[0])
    assert code == 200 and f"follow {iid} 0 --stdin" in r["text"]
    server.wait_idle(cid)
    assert send(action="iv_probe", interview_id=iid, path=[4])[0] == 404
    assert send(action="iv_predict", interview_id="I77")[0] == 404
    assert send(action="iv_predict")[0] == 404                              # an interview's button names its interview

    # an entry's question asked from an interview: the role it is for comes along
    code, r = send(action="mock", entry_id="EXP-002", interview_id=iid, lang="zh")
    assert code == 200 and "星河科技" in r["text"] and "`interview`" in r["text"]
    server.wait_idle(cid)


def test_every_chat_is_told_about_interview_preparation(server):
    note = "\n".join(fn() for fn in server.inst.chats.notes)
    assert "## Interview preparation" in note and "interviews.py" in note and "intro" in note and "【to fill in" in note


def test_records_keep_the_users_words_and_take_the_ais_beside_them(tmp_path):
    """A mock interview is the AI's record; a real round's review is the user's, the AI's feedback beside it."""
    ivs = Interviews(tmp_path / "resume-studio-data")
    iid = ivs.open_for("A3")[0]["id"]
    ivs.add(iid, [{"cat": "tech", "q": "讲讲 RAG", "a": "", "asked": ["一面", "一面", ""]}])
    assert ivs.get(iid)["questions"][0]["asked"] == ["一面"]             # each round once, no empty ones
    m = ivs.add_session(iid, {"items": [{"q": "讲讲 RAG", "a": "检索再生成", "ref": "0", "score": 3, "feedback": "缺少重排序"}],
                               "score": 72, "summary": "基础扎实"})
    assert m["kind"] == "mock" and m["id"] == "S1" and m["items"][0]["score"] == 3
    r = ivs.add_session(iid, {"kind": "real", "round": "一面", "at": "2026-12-10T14:00",
                              "items": [{"q": "自我介绍", "a": "我的原话", "went": "ok"}], "notes": "我的感受"})
    ivs.review(iid, r["id"], {"items": [{"n": 0, "q": "改写", "a": "改写", "feedback": "开头太长", "ref": "0"},
                                        {"q": "为什么离职？", "went": "poor"}], "summary": "准备不足", "score": 60})
    got = next(x for x in ivs.get(iid)["sessions"] if x["id"] == r["id"])
    assert got["items"][0] == {"q": "自我介绍", "a": "我的原话", "went": "ok", "feedback": "开头太长", "ref": "0"}   # the user's words stay
    assert got["items"][1]["q"] == "为什么离职？" and got["notes"] == "我的感受" and got["summary"] == "准备不足"
    with pytest.raises(KeyError):
        ivs.review(iid, r["id"], {"items": [{"n": 9, "feedback": "x"}]})
    with pytest.raises(ValueError):
        ivs.add_session(GENERAL, {"kind": "real", "round": "一面"})      # a real round belongs to an application
    with pytest.raises(ValueError):
        ivs.add_session(iid, {"items": [{"q": "x", "score": 7}]})          # scores are 1-5
    with pytest.raises(ValueError):
        ivs.add_session(iid, {"items": [{"q": "x", "went": "great"}]})
    ivs.edit_session(iid, r["id"], {"notes": "", "items": [{"q": "自我介绍", "a": "改过", "went": "good"}]})
    got = next(x for x in ivs.get(iid)["sessions"] if x["id"] == r["id"])
    assert "notes" not in got and got["items"] == [{"q": "自我介绍", "a": "改过", "went": "good"}] and got["summary"] == "准备不足"
    ivs.delete_session(iid, m["id"])
    assert [x["id"] for x in ivs.get(iid)["sessions"]] == [r["id"]]
    assert ivs.add_session(iid, {"items": []})["id"] == "S3"              # record ids are never reused


def test_claude_records_mock_interviews_and_reviews_with_its_command(data_file, tmp_path):
    hunt_app = "A1"
    ivs = Interviews(data_file.parent / "resume-studio-data")
    iid = ivs.open_for(hunt_app)[0]["id"]
    cli(data_file, "add", iid, "--stdin", stdin='[{"cat": "tech", "q": "讲讲 RAG", "a": "检索再生成"}]')
    code, out = cli(data_file, "session", iid, "--stdin",
                    stdin=json.dumps({"items": [{"q": "讲讲 RAG", "a": "我说的", "ref": "0", "score": 4, "feedback": "好"}], "score": 81, "summary": "不错"}, ensure_ascii=False))
    assert code == 0 and "recorded S1" in out
    code, out = cli(data_file, "record", iid, "--stdin", stdin=json.dumps({"round": "一面", "items": [{"q": "为什么选我们", "went": "poor"}]}, ensure_ascii=False))
    assert code == 0 and "recorded S2" in out
    code, out = cli(data_file, "review", iid, "S2", "--stdin", stdin=json.dumps({"items": [{"n": 0, "feedback": "要提产品"}], "summary": "补公司研究"}, ensure_ascii=False))
    assert code == 0
    code, out = cli(data_file, "tag", iid, "0", "--round", "一面")
    assert code == 0
    code, out = cli(data_file, "show", iid)
    assert "[asked: 一面]" in out and "S1  mock interview" in out and "score 81/100" in out
    assert "S2  real round  一面" in out and "feedback: 要提产品" in out and "summary: 补公司研究" in out
    code, out = cli(data_file, "session", iid, "--stdin", stdin='{"items": [{"q": "x", "score": 9}]}')
    assert code != 0 and "error:" in out


def test_the_window_records_a_round_and_the_buttons_run_a_mock_and_a_review(server):
    a = application(server)
    iid = server.req("POST", "/api/interviews", {"app": a["id"]})[1]["id"]
    code, r = server.req("POST", f"/api/interviews/{iid}/sessions", {"kind": "real", "round": "一面", "at": "2026-12-10"})
    assert code == 200 and r["session"] == "S1"
    sid = r["session"]
    assert server.req("PUT", f"/api/interviews/{iid}/sessions/{sid}",
                      {"items": [{"q": "自我介绍", "a": "我的原话", "went": "good"}], "notes": "顺利"})[0] == 200
    rec = next(x for x in server.req("GET", "/api/interviews")[1]["interviews"] if x["id"] == iid)["sessions"][0]
    assert rec["items"] == [{"q": "自我介绍", "a": "我的原话", "went": "good"}] and rec["notes"] == "顺利"
    assert server.req("PUT", f"/api/interviews/{iid}/sessions/S9", {"notes": "x"})[0] == 404
    assert server.req("POST", f"/api/interviews/{GENERAL}/sessions", {"kind": "real"})[0] == 400
    server.req("POST", f"/api/interviews/{iid}/questions", {"cat": "tech", "q": "讲讲 RAG", "asked": ["一面"]})
    assert next(x for x in server.req("GET", "/api/interviews")[1]["interviews"] if x["id"] == iid)["questions"][0]["asked"] == ["一面"]

    cid = server.req("POST", "/api/chats")[1]["id"]
    send = lambda **b: server.req("POST", f"/api/chats/{cid}/send", {"subset_id": "ALL", **b})  # noqa: E731
    code, r = send(action="iv_mock", interview_id=iid, count=5, scope="todo")
    assert code == 200 and "面试官" in r["text"] and f"session {iid} --stdin" in r["text"] and "共提 5 个问题" in r["text"]
    server.wait_idle(cid)
    assert send(action="iv_mock", interview_id=iid, scope="everything")[0] == 400
    code, r = send(action="iv_review", interview_id=iid, session_id=sid)
    assert code == 200 and f"review {iid} {sid} --stdin" in r["text"] and "一面" in r["text"] and f"tag {iid}" in r["text"]
    server.wait_idle(cid)
    assert send(action="iv_review", interview_id=iid, session_id="S9")[0] == 404
    m = server.req("POST", f"/api/interviews/{iid}/sessions", {"items": []})[1]["session"]
    assert send(action="iv_review", interview_id=iid, session_id=m)[0] == 400      # a mock interview is not reviewed
    assert server.req("DELETE", f"/api/interviews/{iid}/sessions/{sid}")[0] == 200


def test_a_records_links_follow_the_question_they_name_when_one_is_deleted(server):
    """A record names a bank question by its place: with one deleted before it, the feedback showed under another."""
    qs = "/api/interviews/G/questions"
    for q in ("甲", "乙", "丙"):
        server.req("POST", qs, {"cat": "tech", "q": q})
    server.req("POST", qs, {"path": [2], "q": "丙的追问一"})
    server.req("POST", qs, {"path": [2], "q": "丙的追问二"})
    for q in ("一", "二"):
        server.req("POST", "/api/entries/EXP-002/questions", {"q": q})
    refs = ["0", "1", "2", "2.1", "EXP-002/1", "EXP-0021/1", "EXP-002/0", "看不懂"]
    server.req("POST", "/api/interviews/G/sessions", {"kind": "mock", "items": [{"q": r, "ref": r} for r in refs]})
    now = lambda: {x["q"]: x.get("ref") for x in server.req("GET", "/api/interviews")[1]["interviews"][0]["sessions"][0]["items"]}  # noqa: E731
    server.req("POST", qs + "/remove", {"path": [1]})
    assert [now()[r] for r in ("0", "1", "2", "2.1", "EXP-002/1")] == ["0", None, "1", "1.1", "EXP-002/1"]
    server.req("POST", qs + "/remove", {"path": [1, 0]})
    assert now()["2.1"] == "1.0" and now()["2"] == "1"
    server.req("POST", "/api/entries/EXP-002/questions/remove", {"path": [0]})
    assert (now()["EXP-002/1"], now()["EXP-002/0"], now()["EXP-0021/1"], now()["看不懂"]) == ("EXP-002/0", None, "EXP-0021/1", "看不懂")
