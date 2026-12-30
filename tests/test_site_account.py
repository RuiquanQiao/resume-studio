"""Where "Open {site}" goes (autofill/sites.py Site.open_url, 2026-12-17).

A company's site on HotJob: "打开恒川精密" opened the page the last read stopped on, one resume's edit page
(resumeOperation.html?resumeId=…). That resume no longer existed, so the user filled the whole form there and the
site said 简历不存在 and saved nothing. A 网申 site opens at the user's account page, where all their resumes are
listed (个人中心 / 简历管理), recorded by a read as `site.account`; without one, at the company's careers site.
"""
from __future__ import annotations

import json
import threading
from types import SimpleNamespace

from autofill import sites
from autofill.service import Autofill

COMPANY = {"id": "C241", "name": "恒川精密", "site": "https://wecruit.hotjob.cn/SU60/pb/school.html",
           "sites": [{"url": "https://wecruit.hotjob.cn/SU60/pb/school.html", "system": "HotJob"}]}
EDIT_PAGE = "https://wecruit.hotjob.cn/SU60/pb/resumeOperation.html?recruitType=1&resumeId=6b22&tid=5da9&lang=1"
ACCOUNT = "https://wecruit.hotjob.cn/SU60/pb/account.html#/resumeManage"


def company(rec_extra: dict | None = None) -> sites.Site:
    rec = {"id": "co-c241", "kind": "company", "company": "C241", **(rec_extra or {})}
    site = sites.build(rec, {"C241": COMPANY})
    assert site is not None
    return site


def test_a_company_site_never_opens_one_resumes_edit_page():
    # the old code opened the last read's page: one resume's edit page
    assert company().open_url(EDIT_PAGE) == COMPANY["site"]


def test_a_company_site_opens_its_account_page_once_recorded():
    site = company({"account": ACCOUNT})
    assert site.open_url(EDIT_PAGE) == ACCOUNT
    assert site.public()["account"] == ACCOUNT


def test_an_account_page_on_another_site_is_never_opened():
    assert company({"account": "https://evil.example/account"}).open_url(EDIT_PAGE) == COMPANY["site"]


def test_a_platform_still_opens_the_profile_it_last_read():
    li = sites.build({"id": "linkedin", "preset": "linkedin"})
    me = "https://www.linkedin.com/in/someone/"
    assert li.open_url(me) == me
    assert li.open_url("https://elsewhere.example/") == li.home
    assert li.open_url("") == li.home


def fill_on(tmp_path) -> Autofill:
    f = Autofill.__new__(Autofill)
    f.root, f.lock = tmp_path, threading.RLock()
    f.companies = lambda: {"C241": COMPANY}
    f.studio = SimpleNamespace()
    (tmp_path / "sites.json").write_text(json.dumps({"sites": [{"id": "co-c241", "kind": "company", "company": "C241"}]}),
                                         encoding="utf-8")
    return f


SHAPE = {"sections": ["experience", "education"], "basics": ["about"]}


def test_a_read_records_the_account_page(tmp_path):
    f = fill_on(tmp_path)
    site, errs = f.learn(f.site("co-c241"), {**SHAPE, "account": ACCOUNT})
    assert errs == [] and site.account == ACCOUNT
    assert f.site("co-c241").open_url(EDIT_PAGE) == ACCOUNT


def test_a_read_cannot_record_one_resumes_page_or_another_site_as_the_account(tmp_path):
    f = fill_on(tmp_path)
    _, errs = f.learn(f.site("co-c241"), {**SHAPE, "account": EDIT_PAGE})
    assert errs and "lists all" in errs[0]
    _, errs = f.learn(f.site("co-c241"), {**SHAPE, "account": "https://evil.example/me"})
    assert errs and "on this site" in errs[0]
    assert f.site("co-c241").account == ""
