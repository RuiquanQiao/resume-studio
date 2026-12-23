"""The user's applicant details (申请人信息): facts about the user that careers sites ask and a resume doesn't carry.

One structured answer per fact, in the user's own terms, never in any site's: 政治面貌, 证件号码, 大学英语四级成绩,
是否接受地域调配… Each field's name says what it holds and its `example` shows the format, so the user, the window and
the AI all read it the same way.

- PRESETS: the facts most sites ask, there from the start (empty until the user answers); the user (or the AI, for a
  fact about the user in general) adds more under a clear name (`add`). A site's own wording never becomes a field:
  which field answers a site's field is that site's business, kept with its route (autofill/service.py `form_map`);
- a site's field is matched to a field here by the field's name or `aliases` when nothing else is said (婚恋情况 is
  婚姻状况); the AI records the rest once per site, with a rule where the site asks it another way (四级是否≥425分
  from 大学英语四级成绩), and Resume Studio fills from that record without the AI;
- name, phone, e-mail, degree, school and graduation come from the resume itself (DERIVED): never kept twice;
- "relatives at this company" (亲属回避) depends on the company: it is answered from the user's list of the
  companies where they have relatives (`relatives`), and only once the user said that list is complete;
- sensitive values (证件号码, 家庭住址, 紧急联系人电话) are typed into the site by Resume Studio itself
  (`browser.py type <ref> --fact <name>`) and hidden from the AI everywhere else (`redact`).

Kept in `resume-studio-data/autofill/facts.json` next to the data file (personal data: git-ignored)."""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from core.atomic import replace as atomic_replace

ETHNIC_GROUPS = ["汉族", "蒙古族", "回族", "藏族", "维吾尔族", "苗族", "彝族", "壮族", "布依族", "朝鲜族", "满族", "侗族", "瑶族",
                 "白族", "土家族", "哈尼族", "哈萨克族", "傣族", "黎族", "傈僳族", "佤族", "畲族", "高山族", "拉祜族", "水族", "东乡族",
                 "纳西族", "景颇族", "柯尔克孜族", "土族", "达斡尔族", "仫佬族", "羌族", "布朗族", "撒拉族", "毛南族", "仡佬族", "锡伯族",
                 "阿昌族", "普米族", "塔吉克族", "怒族", "乌孜别克族", "俄罗斯族", "鄂温克族", "德昂族", "保安族", "裕固族", "京族",
                 "塔塔尔族", "独龙族", "鄂伦春族", "赫哲族", "门巴族", "珞巴族", "基诺族"]

def _t(text: str) -> str:
    """Marks a name the window translates (scripts/i18n_keys.py collects it); the stored name stays English."""
    return text


# key -> (English name the window translates, the wordings sites use, kind, options, sensitive)
# kind: "choice" (one of `options`; a site's own wording of an option still matches it), "text", "date" (YYYY-MM-DD)
PRESETS: dict[str, dict[str, Any]] = {
    "gender": {"group": "basic", "name": _t("Gender"), "aliases": ["性别", "gender", "sex"], "kind": "choice", "options": ["男", "女"]},
    "birth_date": {"group": "basic", "name": _t("Date of birth"), "aliases": ["出生日期", "出生年月", "生日", "date of birth", "birthday"], "kind": "date"},
    "ethnicity": {"group": "basic", "name": _t("Ethnic group"), "aliases": ["民族", "ethnicity"], "kind": "choice", "options": ETHNIC_GROUPS},
    "political": {"group": "basic", "name": _t("Political affiliation"), "aliases": ["政治面貌", "political status"], "kind": "choice",
                  "options": ["中共党员", "中共预备党员", "共青团员", "民主党派", "无党派人士", "群众"]},
    "marital": {"group": "basic", "name": _t("Marital status"), "aliases": ["婚姻状况", "婚恋情况", "婚育状况", "婚育情况", "婚否", "marital status"],
                "kind": "choice", "options": ["未婚", "已婚", "离异", "丧偶"]},
    "health": {"group": "basic", "name": _t("Health"), "aliases": ["健康状况", "身体状况", "health"], "kind": "choice", "options": ["健康", "良好", "一般"]},
    "id_type": {"group": "identity", "name": _t("ID type"), "aliases": ["证件类型", "id type"], "kind": "choice",
                "options": ["居民身份证", "护照", "港澳居民来往内地通行证", "台湾居民来往大陆通行证", "外国人永久居留身份证"]},
    "id_number": {"group": "identity", "name": _t("ID number"), "aliases": ["证件号码", "证件号", "身份证号", "身份证号码", "护照号码", "id number"],
                  "kind": "text", "sensitive": True},
    "native_place": {"group": "identity", "name": _t("Native place"), "aliases": ["籍贯"], "kind": "text"},
    "hukou": {"group": "identity", "name": _t("Household registration"), "aliases": ["户口所在地", "户籍所在地", "户籍", "户口"], "kind": "text"},
    "origin": {"group": "identity", "name": _t("Place of origin as a student"), "aliases": ["生源地", "生源所在地"], "kind": "text"},
    "residence": {"group": "identity", "name": _t("Current city"), "aliases": ["现居住地", "现居住城市", "现居城市", "现居地", "所在城市", "current city"], "kind": "text"},
    "address": {"group": "identity", "name": _t("Home address"), "aliases": ["家庭住址", "家庭地址", "通讯地址", "通信地址", "联系地址", "home address", "address"],
                "kind": "text", "sensitive": True},
    "available": {"group": "intent", "name": _t("Available from"), "aliases": ["可到岗时间", "最快到岗时间", "到岗时间", "可入职时间", "available from"], "kind": "text"},
    "salary": {"group": "intent", "name": _t("Expected salary"), "aliases": ["期望薪资", "期望月薪", "期望综合月薪", "期望年薪", "expected salary"], "kind": "text"},
    "source": {"group": "intent", "name": _t("Where you heard of the opening"), "aliases": ["招聘信息来源", "信息来源", "获知渠道", "了解渠道", "获取招聘信息渠道"],
               "kind": "text"},
    "emergency_name": {"group": "emergency", "name": _t("Emergency contact"), "aliases": ["紧急联系人", "紧急联系人姓名", "emergency contact"], "kind": "text"},
    "emergency_relation": {"group": "emergency", "name": _t("Emergency contact's relation"), "aliases": ["紧急联系人关系", "与紧急联系人关系", "与本人关系"], "kind": "text"},
    "emergency_phone": {"group": "emergency", "name": _t("Emergency contact's phone"), "aliases": ["紧急联系人电话", "紧急联系人手机", "紧急联系电话", "紧急联系人方式", "紧急联系方式", "紧急联系人联系方式"],
                        "kind": "text", "sensitive": True},
    # languages and research
    "cet4": {"group": "education", "name": _t("CET-4 score"), "example": _t("e.g. 560"), "kind": "text",
             "aliases": ["大学英语四级成绩", "大学英语四级", "英语四级成绩", "英语四级", "四级成绩", "cet-4", "cet4", "cet-4 score"]},
    "cet6": {"group": "education", "name": _t("CET-6 score"), "example": _t("e.g. 520"), "kind": "text",
             "aliases": ["大学英语六级成绩", "大学英语六级", "英语六级成绩", "英语六级", "六级成绩", "cet-6", "cet6", "cet-6 score"]},
    "ielts": {"group": "education", "name": _t("IELTS overall score"), "example": _t("e.g. 7.0"), "kind": "text",
              "aliases": ["雅思总分", "雅思成绩", "雅思", "ielts", "ielts score"]},
    "toefl": {"group": "education", "name": _t("TOEFL total score"), "example": _t("e.g. 100"), "kind": "text",
              "aliases": ["托福总分", "托福成绩", "托福", "toefl", "toefl score"]},
    "other_language": {"group": "education", "name": _t("Other language certificates and scores"), "kind": "text",
                       "example": _t("e.g. JLPT N2; none: leave empty"), "aliases": ["其他外语证书及成绩", "其他外语证书", "其他语言证书", "第二外语"]},
    "english_speaking": {"group": "education", "name": _t("English listening and speaking"), "kind": "choice", "options": ["一般", "良好", "熟练", "精通"],
                         "aliases": ["英语听说能力", "外语听说能力", "听说能力", "英语口语水平", "英语口语"]},
    "publications": {"group": "education", "name": _t("Papers and patents"), "kind": "text",
                     "example": _t("e.g. none; or each: title, journal or patent number, year"),
                     "aliases": ["论文与专利", "论文及专利", "专利论文", "发表论文", "科研成果", "论文", "专利"]},
    # job preferences
    "cities": {"group": "intent", "name": _t("Preferred work cities"), "example": _t("e.g. Shanghai, Suzhou, Nanjing"), "kind": "text",
               "aliases": ["期望工作城市", "期望工作地", "期望工作地点", "意向城市", "意向工作地", "意向工作城市", "期望城市"]},
    "relocate": {"group": "intent", "name": _t("Open to assignment to another city"), "kind": "choice", "options": ["是", "否"],
                 "aliases": ["是否接受地域调配", "是否服从地域调配", "是否服从工作地点调配", "是否接受工作地点调剂", "是否接受异地工作"]},
    "reassign": {"group": "intent", "name": _t("Open to assignment to another role"), "kind": "choice", "options": ["是", "否"],
                 "aliases": ["是否接受岗位调配", "是否服从岗位调配", "是否接受岗位调剂", "是否服从岗位调剂", "是否接受调剂"]},
    # other
    "hobbies": {"group": "other", "name": _t("Interests and hobbies"), "example": _t("e.g. long-distance running, photography"), "kind": "text",
                "aliases": ["特长爱好", "兴趣爱好", "爱好特长", "个人特长", "特长", "爱好"]},
}
RELATIVES = {"name": _t("Relatives at the company"), "aliases": ["是否有亲属在本公司", "是否有亲属在本公司任职", "是否有亲属在本公司工作", "是否有亲属在本单位",
                                                          "亲属关系", "亲属回避", "是否有亲友在本公司", "relatives at the company"]}
# what the resume's own profile already says: never kept here as well
DERIVED: dict[str, list[str]] = {"name": ["姓名", "名字", "name", "full name"],
                                 "phone": ["手机", "手机号", "手机号码", "移动电话", "联系电话", "电话", "phone", "mobile"],
                                 "email": ["邮箱", "电子邮箱", "邮件", "email", "e-mail"],
                                 # the resume's latest education entry
                                 "degree": ["最高学历", "学历", "最高学位", "highest degree"],
                                 "school": ["毕业院校", "毕业学校", "最高学历毕业院校", "school"],
                                 "graduation": ["毕业时间", "毕业日期", "预计毕业时间", "毕业年月", "graduation date"]}
_FRESH = re.compile(r"是否(\d{4})届(应届)?毕业生")   # 是否2027届应届毕业生: from the latest education's end
# what the resume answers, as the window names it where a site's field is matched to it
DERIVED_NAMES = {"name": _t("Name (from the resume)"), "phone": _t("Phone (from the resume)"), "email": _t("E-mail (from the resume)"),
                 "degree": _t("Highest degree (from the resume)"), "school": _t("School (from the resume)"),
                 "graduation": _t("Graduation date (from the resume)")}
KINDS = ("text", "choice", "date")
# the groups the window shows, in order, by what the field is about (never by where it came from)
GROUPS = {"basic": _t("Basic information"), "identity": _t("ID and residence"), "emergency": _t("Emergency contact"),
          "intent": _t("Job preferences"), "education": _t("Languages and research"), "other": _t("Other")}
_GUESS = [("emergency", r"紧急"), ("education", r"排名|绩点|gpa|挂科|英语|四级|六级|cet|雅思|托福|ielts|toefl|专业|学历|学位|奖学金|成绩|分数|听说|外语|导师|论文|专利|学制|实验室"),
          ("identity", r"证件|户口|户籍|籍贯|身份证|护照|住址|地址|居住|生源"),
          ("intent", r"意向|期望|到岗|入职|调剂|调配|实习时长|每周|薪|城市|工作地|渠道|来源|推荐人|内推"),
          ("basic", r"身高|体重|血型|宗教|性别|年龄|出生|民族|婚|健康|政治")]


_DATE = re.compile(r"日期|生日|出生年月|年月日|到岗时间|入职时间|可到岗|开始时间|结束时间|date|birthday", re.I)
_YES_NO = re.compile(r"是否|有无|^(are|do|did|have|has|is|will|can|would)\s+you\b", re.I)


def guess_kind(label: str) -> tuple[str, list[str]]:
    """What kind of answer a field a site asked takes, by its wording: a date (日期, 生日), a yes/no choice (是否…),
    else text. The user can change it on the field."""
    if _DATE.search(label):
        return "date", []
    if _YES_NO.search(label):
        return "choice", (["是", "否"] if re.search(r"[\u4e00-\u9fff]", label) else ["Yes", "No"])
    return "text", []


def guess_group(label: str) -> str:
    """The group a field a site asked belongs in, by its wording; "other" when nothing says."""
    n = norm(label)
    return next((g for g, rx in _GUESS if re.search(rx, n)), "other")

_NOISE = re.compile(r"^\s*(请选择|请填写|请输入|选择|填写)|[（(][^）)]*[）)]|[*＊:：?？\s·/、，,.。_\-]+")


def norm(label: str) -> str:
    """A field's name as a site words it, reduced to what decides which field it is: no 请选择/请填写, no bracketed
    remark (（税前）), no punctuation, no spaces, lower case."""
    return _NOISE.sub("", str(label or "")).lower()


class Facts:
    def __init__(self, root: Path):
        self.root = root
        self.path = root / "facts.json"
        self.lock = threading.RLock()
        self.on_change = lambda: None   # the window is told (autofill/api.py): a read takes fields in by itself

    # ---- the file ----------------------------------------------------------------------------
    def _raw(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        atomic_replace(tmp, self.path)

    def fields(self) -> list[dict]:
        """Every field: the presets first (in their order, with what the user answered), then the ones taken in."""
        raw = self._raw()
        kept = {str(f.get("id")): f for f in raw.get("fields") or [] if isinstance(f, dict) and f.get("id")}
        out = []
        for key, p in PRESETS.items():
            f = kept.get(key) or {}
            out.append({"id": key, "preset": True, "group": f.get("group") if f.get("group") in GROUPS else p["group"],
                        "per_company": bool(f.get("per_company")), "name": p["name"], "aliases": list(p["aliases"]) + [a for a in f.get("aliases") or [] if a not in p["aliases"]],
                        "kind": p["kind"], "options": list(p.get("options") or []), "sensitive": bool(p.get("sensitive")),
                        "example": p.get("example", ""), "value": str(f.get("value") or ""), "at": f.get("at")})
        for fid, f in kept.items():
            if fid in PRESETS or f.get("seen_on"):   # seen_on: a site's own wording taken in by an older version; gone
                continue
            out.append({"id": fid, "preset": False, "group": f.get("group") if f.get("group") in GROUPS else guess_group(str(f.get("name") or "")),
                        "per_company": bool(f.get("per_company")), "name": str(f.get("name") or ""), "aliases": list(f.get("aliases") or []),
                        "kind": f.get("kind") if f.get("kind") in KINDS else "text", "options": [str(o) for o in f.get("options") or []],
                        "sensitive": bool(f.get("sensitive")), "example": str(f.get("example") or ""), "value": str(f.get("value") or ""),
                        "at": f.get("at")})
        return out

    def relatives(self) -> dict:
        r = self._raw().get("relatives") or {}
        return {"checked": bool(r.get("checked")),
                "entries": [{"id": str(e.get("id") or ""), "company": str(e.get("company") or ""), "company_name": str(e.get("company_name") or ""),
                             "relation": str(e.get("relation") or ""), "name": str(e.get("name") or ""), "position": str(e.get("position") or "")}
                            for e in r.get("entries") or [] if isinstance(e, dict)]}

    def _save_field(self, f: dict) -> None:
        raw = self._raw()
        rest = [x for x in raw.get("fields") or [] if isinstance(x, dict) and x.get("id") != f["id"]]
        keep = {k: f[k] for k in ("id", "name", "aliases", "kind", "options", "sensitive", "example", "value", "at", "group", "per_company") if k in f}
        if f["id"] in PRESETS:   # the preset says the rest
            keep = {"id": f["id"], "value": f.get("value", ""), "at": f.get("at"),
                    "group": f.get("group") if f.get("group") != PRESETS[f["id"]]["group"] else None, "per_company": bool(f.get("per_company")),
                    "aliases": [a for a in f.get("aliases") or [] if a not in PRESETS[f["id"]]["aliases"]]}
        raw["fields"] = [*rest, keep]
        self._write(raw)

    # ---- which field a site's label is ------------------------------------------------------------
    def find(self, label: str) -> dict | None:
        """The field a site's label asks for (its name or one of its wordings), or None."""
        n = norm(label)
        if not n:
            return None
        for f in self.fields():
            if n in {norm(f["name"]), *(norm(a) for a in f["aliases"])}:
                return f
        return None

    @staticmethod
    def derived(label: str) -> str:
        """What the resume itself says, when the label asks for it ("name", "phone", "email", "degree", "school",
        "graduation", "fresh:<year>"), else ""."""
        n = norm(label)
        m = _FRESH.search(n)
        if m:
            return "fresh:" + m.group(1)
        return next((k for k, words in DERIVED.items() if n in {norm(w) for w in words}), "")

    @staticmethod
    def is_relatives(label: str) -> bool:
        n = norm(label)
        return bool(n) and (n in {norm(a) for a in RELATIVES["aliases"]} or ("亲属" in n and ("本公司" in n or "本单位" in n or "任职" in n)))

    # ---- a field of the user's own ------------------------------------------------------------------
    def add(self, name: str, *, kind: str = "", options: list[str] | None = None, sensitive: bool | None = None,
            group: str = "", example: str = "", per_company: bool = False) -> dict:
        """A new field, under a name that says what it holds (大学英语专业四级成绩, not a site's column 成绩). Its kind
        is guessed from the name unless given; the user can change it."""
        name = re.sub(r"\s+", " ", str(name or "")).strip(" *＊:：")
        if not norm(name):
            raise ValueError("a field needs a name")
        if self.derived(name) or self.is_relatives(name):
            raise ValueError(f"“{name}” comes from the resume or the relatives list already")
        with self.lock:
            other = self.find(name)
            if other is not None:
                raise ValueError(f"“{name}” is already the field {other['name']}")
            fid = "c" + str(int(time.time() * 1000))
            while any(x["id"] == fid for x in self.fields()):
                fid = "c" + str(int(fid[1:]) + 1)
            gk, go = guess_kind(name)
            f = {"id": fid, "preset": False, "group": group if group in GROUPS else guess_group(name), "per_company": bool(per_company),
                 "name": name, "aliases": [], "kind": kind if kind in KINDS else ("choice" if options else gk),
                 "options": [str(o) for o in options or []] or (go if kind not in KINDS else []), "sensitive": bool(sensitive),
                 "example": str(example or ""), "value": "", "at": None}
            self._save_field(f)
        self.on_change()
        return f

    def set(self, fid: str, *, value: str | None = None, name: str | None = None, alias: str | None = None,
            kind: str | None = None, options: list[str] | None = None, sensitive: bool | None = None,
            group: str | None = None, per_company: bool | None = None) -> dict:
        """The user's (or the AI's) answer, or a change to a field taken in. A preset's name and kind stay its own."""
        with self.lock:
            f = next((x for x in self.fields() if x["id"] == fid), None)
            if f is None:
                raise KeyError(fid)
            if value is not None:
                v = str(value).strip()
                if v and f["kind"] == "choice" and f["options"] and v not in f["options"]:
                    hit = next((o for o in f["options"] if norm(o) == norm(v)), None)
                    if hit is None and f["preset"]:
                        raise ValueError(f"{f['name']} is one of: {', '.join(f['options'])}")
                    v = hit or v
                    if hit is None:
                        f["options"].append(v)
                if v and f["kind"] == "date" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                    raise ValueError("a date is YYYY-MM-DD")
                f["value"], f["at"] = v, time.time()
            if alias:
                a = str(alias).strip()
                other = self.find(a)
                if other is not None and other["id"] != fid:
                    raise ValueError(f"“{a}” is already a wording of {other['name']}")
                if a and norm(a) not in {norm(f["name"]), *(norm(x) for x in f["aliases"])}:
                    f["aliases"].append(a)
            if group in GROUPS:
                f["group"] = group
            if per_company is not None:   # its answer differs by company: kept on each company, not here
                f["per_company"] = bool(per_company)
            if not f["preset"]:
                if name is not None and str(name).strip():
                    f["name"] = str(name).strip()
                if kind in KINDS:
                    f["kind"] = kind
                if options is not None:
                    f["options"] = [str(o).strip() for o in options if str(o).strip()]
                elif kind == "choice" and f["value"] and f["value"] not in f["options"]:
                    f["options"].append(f["value"])   # the answer it has is one of the choices from now on
                if sensitive is not None:
                    f["sensitive"] = bool(sensitive)
            self._save_field(f)
        self.on_change()
        return f

    def remove(self, fid: str) -> None:
        """A field taken in goes (a preset only loses its answer)."""
        with self.lock:
            if fid in PRESETS:
                self.set(fid, value="")
                return
            raw = self._raw()
            raw["fields"] = [x for x in raw.get("fields") or [] if isinstance(x, dict) and x.get("id") != fid]
            self._write(raw)

    # ---- answers that differ by company (a field marked per_company) --------------------------------------
    def company_answers(self, company_id: str) -> dict[str, str]:
        return {str(k): str(v) for k, v in ((self._raw().get("by_company") or {}).get(company_id) or {}).items()}

    def by_company(self) -> dict[str, dict[str, str]]:
        return {c: {str(k): str(v) for k, v in a.items()} for c, a in (self._raw().get("by_company") or {}).items() if isinstance(a, dict)}

    def set_company(self, company_id: str, fid: str, value: str) -> dict[str, str]:
        with self.lock:
            f = next((x for x in self.fields() if x["id"] == fid), None)
            if f is None:
                raise KeyError(fid)
            if not company_id:
                raise ValueError("no company")
            raw = self._raw()
            allc = raw.setdefault("by_company", {})
            mine = allc.setdefault(company_id, {})
            v = str(value or "").strip()
            if v:
                mine[fid] = v
            else:
                mine.pop(fid, None)
            if not mine:
                allc.pop(company_id, None)
            self._write(raw)
            return dict(mine)

    # ---- relatives at a company (亲属回避) -------------------------------------------------------------
    def set_relatives(self, *, checked: bool | None = None, entries: list[dict] | None = None) -> dict:
        with self.lock:
            raw = self._raw()
            r = self.relatives()
            if checked is not None:
                r["checked"] = bool(checked)
            if entries is not None:
                clean = []
                for n, e in enumerate(entries):
                    if not isinstance(e, dict):
                        continue
                    clean.append({"id": str(e.get("id") or f"r{int(time.time() * 1000)}{n}"),
                                  **{k: str(e.get(k) or "").strip() for k in ("company", "company_name", "relation", "name", "position")}})
                r["entries"] = [e for e in clean if e["company"] or e["company_name"]]
            raw["relatives"] = r
            self._write(raw)
            return r

    def relatives_at(self, company_id: str, company_name: str = "") -> list[dict] | None:
        """The user's relatives at this company: a list (empty: none there), or None while the user hasn't said the
        list is complete and the company isn't on it (then the answer is the user's to give)."""
        r = self.relatives()
        cn = norm(company_name)
        here = [e for e in r["entries"] if (company_id and e["company"] == company_id) or (cn and norm(e["company_name"]) == cn)]
        if here:
            return here
        return [] if r["checked"] else None

    # ---- what a site's field should say -------------------------------------------------------------
    def answer(self, label: str, *, company_id: str = "", company_name: str = "", lang: str = "zh",
               profile: dict | None = None, doc: dict | None = None) -> tuple[str, dict | None]:
        """(the value a field worded `label` should hold, the field it is) — "" when nothing known answers it."""
        target = self.match(label)
        if not target:
            return "", None
        return self.value_of(target, company_id=company_id, company_name=company_name, lang=lang, doc=doc or {"profile": profile or {}})

    def value_of(self, target: str, *, company_id: str = "", company_name: str = "", lang: str = "zh",
                 doc: dict | None = None) -> tuple[str, dict | None]:
        """(what `target` says, the field it is): a field's id, a DERIVED key, "fresh:<year>" or "relatives"."""
        doc = doc or {}
        if target == "relatives":
            rel = self.relatives_at(company_id, company_name)
            if rel is None:
                return "", {"id": "relatives", "name": RELATIVES["name"], "sensitive": False, "kind": "choice"}
            yes, no = ("是", "否") if lang.startswith(("zh", "ja")) else ("Yes", "No")
            return (yes if rel else no), {"id": "relatives", "name": RELATIVES["name"], "sensitive": False, "kind": "choice"}
        if target in DERIVED or target.startswith("fresh:"):
            got = _from_profile(doc.get("profile") or {}, target, lang) if target in ("name", "phone", "email") else _from_education(doc, target, lang)
            return got, {"id": target, "name": DERIVED_NAMES.get(target, target), "sensitive": False, "kind": "text", "derived": True}
        f = next((x for x in self.fields() if x["id"] == target), None)
        if f is None:
            return "", None
        if f["per_company"]:
            return self.company_answers(company_id).get(f["id"], ""), f
        return f["value"], f

    def match(self, label: str) -> str:
        """The target that answers a site's field by its wording alone: "relatives", a DERIVED key, "fresh:<year>", a
        field's id; "" for none."""
        if self.is_relatives(label):
            return "relatives"
        d = self.derived(label)
        if d:
            return d
        f = self.find(label)
        return f["id"] if f else ""

    def same(self, a: str, b: str) -> bool:
        return norm(a) == norm(b)

    # ---- never shown to the AI ------------------------------------------------------------------
    def secrets(self) -> list[tuple[str, str]]:
        """(value, field name) of every sensitive answer, longest first."""
        out = [(f["value"], f["name"]) for f in self.fields() if f["sensitive"] and len(f["value"]) >= 4]
        return sorted(out, key=lambda x: -len(x[0]))

    def redact(self, obj: Any) -> Any:
        """`obj` with every sensitive answer replaced by a mark that names the field, in any string inside it."""
        hide = self.secrets()
        if not hide:
            return obj

        def one(s: str) -> str:
            for v, name in hide:
                if v in s:
                    s = s.replace(v, f"[hidden: {name}]")
            return s

        def walk(x: Any) -> Any:
            if isinstance(x, str):
                return one(x)
            if isinstance(x, list):
                return [walk(y) for y in x]
            if isinstance(x, dict):
                return {k: walk(v) for k, v in x.items()}
            return x
        return walk(obj)

    def for_ai(self, company_id: str = "") -> list[dict]:
        """What the AI may read: every field, with a sensitive answer only said to be there; a field answered per
        company with this company's answer."""
        out = []
        here = self.company_answers(company_id) if company_id else {}
        for f in self.fields():
            v = here.get(f["id"], "") if f["per_company"] else f["value"]
            if f["sensitive"] and v:
                v = f"(saved, hidden: type it with `type <ref> --fact \"{f['name']}\"`)"
            out.append({"id": f["id"], "name": f["name"], "aliases": f["aliases"], "kind": f["kind"], **({"example": f["example"]} if f.get("example") else {}),
                        **({"options": f["options"]} if f["kind"] == "choice" and len(f["options"]) <= 12 else {}),
                        "value": v, **({"sensitive": True} if f["sensitive"] else {}), **({"per_company": True} if f["per_company"] else {})})
        return out


def _from_profile(profile: dict, what: str, lang: str = "zh") -> str:
    """The resume profile's name, phone or e-mail in the site's language (the profile keeps one per language)."""
    from resume import model
    if what == "name":
        return model.tr(profile.get("name"), lang).strip()
    for c in profile.get("contacts") or []:
        if not isinstance(c, dict):
            continue
        label = str(c.get("label") or c.get("kind") or "").lower()
        val = model.tr(c.get("value"), lang).strip()
        if what == "email" and (label in ("email", "mail") or "@" in val):
            return val
        if what == "phone" and label in ("phone", "tel", "mobile"):
            return val
    return ""


def _from_education(doc: dict, what: str, lang: str = "zh") -> str:
    """What the resume's latest education entry says: the degree (硕士), the school without the resume's notes in
    brackets, the end as YYYY-MM, or 是/否 for 是否<year>届毕业生."""
    from resume import model
    secs = {s.get("id") for s in doc.get("sections") or [] if str(s.get("kind") or s.get("id") or "") == "education"} | {"education"}
    edu = sorted((e for e in doc.get("entries") or [] if e.get("section") in secs), key=lambda e: str(e.get("end") or e.get("start") or ""))
    if not edu:
        return ""
    last = edu[-1]
    end = str(last.get("end") or "")
    if what.startswith("fresh:"):
        if not re.fullmatch(r"\d{4}-\d{2}", end):
            return ""
        yes = end[:4] == what.split(":")[1]
        return ("是" if yes else "否") if lang.startswith(("zh", "ja")) else ("Yes" if yes else "No")
    if what == "graduation":
        return end if re.fullmatch(r"\d{4}-\d{2}", end) else ""
    title = model.tr(last.get("title"), lang)
    if what == "degree":
        for word, level in (("博士", "博士"), ("硕士", "硕士"), ("学士", "本科"), ("本科", "本科"), ("专科", "专科"), ("大专", "专科"),
                            ("phd", "PhD"), ("doctor", "PhD"), ("master", "Master"), ("bachelor", "Bachelor")):
            if word in title.lower():
                return level
        return ""
    if what == "school":
        return re.sub(r"[（(][^）)]*[）)]", "", model.tr(last.get("subtitle") or last.get("org"), lang)).strip()
    return ""


# ---- a site asking a fact another way: a rule recorded with the site's field (autofill/service.py form_map) ----
RULE_OPS = (">=", ">", "<=", "<", "=", "!=", "filled")
_NONE = {"", "无", "没有", "暂无", "none", "no", "n/a", "na", "-"}


def apply_rule(value: str, rule: dict | None) -> str:
    """What a site's field says, worked out from the field it is matched to:
    - {"op": ">=", "than": "425", "yes": "是", "no": "否"}: a yes/no by comparing the number in `value`
      (大学英语四级成绩 560 → 四级是否≥425分: 是); "=" and "!=" compare text; "filled": anything but empty / 无;
    - {"as": {"共青团员": "中国共产主义青年团团员"}}: the site's own wording of an answer.
    "" while `value` is empty (nothing to work out from), except for "filled"."""
    v = str(value or "").strip()
    if not rule:
        return v
    if rule.get("as"):
        return str(rule["as"].get(v, v))
    op = rule.get("op")
    if op not in RULE_OPS:
        return v
    yes, no = str(rule.get("yes") or "是"), str(rule.get("no") or "否")
    if op == "filled":
        return no if v.lower() in _NONE else yes
    if not v:
        return ""
    than = str(rule.get("than") or "")
    if op in ("=", "!="):
        hit = norm(v) == norm(than)
        return yes if hit == (op == "=") else no
    m, n = re.search(r"-?\d+(?:\.\d+)?", v), re.search(r"-?\d+(?:\.\d+)?", than)
    if not m or not n:
        return ""
    a, b = float(m.group()), float(n.group())
    return yes if {">=": a >= b, ">": a > b, "<=": a <= b, "<": a < b}[op] else no
