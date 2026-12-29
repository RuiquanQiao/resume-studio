"""What the user's Claude Code offers: models, effort levels, slash commands, account.

Claude Code answers an `initialize` control request on its stream-json channel with the
same lists its own UI shows (models with their supported effort levels, every slash
command and skill, output styles, the account). No model is called, so this costs nothing.
core.agents.AgentInfo caches the answer in `resume-studio-data/.cache/claude-info.json` so the UI has it at once on the next start.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Any

from .i18n import t

EFFORTS = ["low", "medium", "high", "xhigh", "max"]

# Claude Code's own model menu (desktop app) lists these; the CLI's aliases can lag behind
# (`sonnet` may still mean Sonnet 5), so the newest ids come first and the CLI's own list
# fills "More models". Descriptions stay English; the page translates them. Update this table when a new model ships; nothing else depends on it.
LATEST = [
    {"value": "claude-opus-5-5", "name": "Opus 5.5", "desc": "Best for everyday, complex tasks", "effort": True},
    {"value": "claude-sonnet-5-5", "name": "Sonnet 5.5", "desc": "Efficient for routine tasks", "effort": True},
    {"value": "claude-fable-5-1", "name": "Fable 5.1", "desc": "Most capable for your hardest and longest-running tasks", "effort": True, "tag": "Requires usage credits"},
    {"value": "claude-haiku-4-5-20251001", "name": "Haiku 4.5", "desc": "Fastest for quick answers", "effort": False},
]

CREDITS = "Requires usage credits"

_MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-\[\]]{0,120}$")   # Pi names models provider/id[:thinking]


def valid_model_id(value: Any) -> bool:
    """Passed to the CLI as one argv item; the command may be a .cmd shim, so keep it shell-inert."""
    return isinstance(value, str) and bool(_MODEL_ID.match(value))


def model_name(model_id: str | None) -> str:
    """claude-opus-5-5 -> Opus 5.5, claude-haiku-4-5-20251001 -> Haiku 4.5, sonnet -> Sonnet."""
    if not model_id:
        return ""
    s = str(model_id)
    one_m = s.endswith("[1m]")
    s = s.removesuffix("[1m]")
    m = re.match(r"^(?:claude-)?([a-z]+)((?:-\d+)*)(?:-\d{8})?$", s)
    if not m:
        return str(model_id)
    family = m.group(1).capitalize()
    nums = [n for n in m.group(2).split("-") if n]
    if nums and len(nums[-1]) == 8:   # a date suffix
        nums = nums[:-1]
    name = family + (" " + ".".join(nums) if nums else "")
    return name + (" · 1M context" if one_m else "")


def normalize(raw: dict) -> dict:
    """The initialize answer, shaped for the UI."""
    cli_models = raw.get("models") or []
    default = next((m for m in cli_models if m.get("value") == "default"), None)
    by_resolved: dict[str, dict] = {}
    for m in cli_models:
        if m.get("value") != "default" and m.get("resolvedModel"):
            by_resolved.setdefault(str(m["resolvedModel"]), m)

    main: list[dict] = []
    for x in LATEST:
        item = dict(x)
        cli = by_resolved.pop(x["value"], None)
        if cli:   # the CLI knows this model: use its value (it may carry a context suffix) and effort list
            item["value"] = cli["value"]
            item["efforts"] = cli.get("supportedEffortLevels") or (EFFORTS if cli.get("supportsEffort") else [])
            item["auto_mode"] = bool(cli.get("supportsAutoMode"))
        else:
            item["efforts"] = EFFORTS if x["effort"] else []
            item["auto_mode"] = x["effort"]
        item["resolved"] = x["value"]
        item.pop("effort", None)
        main.append(item)

    more: list[dict] = []
    for resolved, m in by_resolved.items():
        # "Opus 4.8 · Best for…" in older versions; the name in displayName and only what it is good for here since 2.1.288
        name, *parts = [p.strip() for p in str(m.get("description") or "").split(" · ")]
        if m.get("displayName") and not parts and name != model_name(resolved):
            name, parts = str(m["displayName"]), [name] if name else []
        more.append({"value": m["value"], "name": name or model_name(resolved), "resolved": resolved,
                     "desc": ", ".join(p for p in parts if p != CREDITS) or f"Claude Code alias {m['value']}",
                     "tag": CREDITS if CREDITS in parts else None,
                     "efforts": m.get("supportedEffortLevels") or (EFFORTS if m.get("supportsEffort") else []),
                     "auto_mode": bool(m.get("supportsAutoMode"))})

    default_resolved = str((default or {}).get("resolvedModel") or "")
    commands = []
    for c in raw.get("commands") or []:
        desc = str(c.get("description") or "")
        source = ""
        hit = re.search(r"\s\((user|project|plugin|bundled|managed)\)$", desc)
        if hit:
            source, desc = hit.group(1), desc[: hit.start()]
        commands.append({"name": c.get("name"), "desc": desc, "hint": c.get("argumentHint") or "",
                         "aliases": c.get("aliases") or [], "source": source})
    account = raw.get("account") or {}
    return {
        "models": main, "more_models": more,
        "default_model": {"resolved": default_resolved, "name": model_name(default_resolved) or "Claude Code default"},
        "efforts": EFFORTS,
        "commands": commands,
        "agents": [{"name": a.get("name"), "desc": a.get("description", "")} for a in raw.get("agents") or []],
        "output_style": raw.get("output_style"),
        "output_styles": raw.get("available_output_styles") or [],
        "permission_mode": raw.get("current_permission_mode") or "default",
        "account": {"email": account.get("email"), "plan": account.get("subscriptionType"),
                    "provider": account.get("apiProvider")},
    }


def fetch(prefix: list[str], cwd: Path, timeout: float) -> dict:
    """What core.agents.AgentInfo asks every agent for: here, Claude Code's `initialize` answer."""
    raw = probe(prefix, cwd, timeout)
    data = normalize(raw)
    picked = configured_model(cwd)
    if picked:   # the CLI reports its built-in default; a model set in the settings is what actually runs
        hit = next((m for m in raw.get("models") or [] if m.get("value") == picked), None)
        resolved = str((hit or {}).get("resolvedModel") or picked)
        data["default_model"] = {"resolved": resolved, "name": model_name(resolved) or picked}
    data["account"]["plan"] = current_plan(data["account"], config_file())
    data["signed_in"] = True if data["account"].get("email") or data["account"].get("provider") else None
    return data


# The plan Claude Code reports is the one stored when the user signed in; an upgrade (Pro -> Max)
# reaches only the organization record in .claude.json, so that record wins when the two disagree.
_ORG_PLANS = {"claude_pro": "Claude Pro", "claude_max": "Claude Max", "claude_team": "Claude Team",
              "claude_enterprise": "Claude Enterprise"}


def config_file() -> Path:
    """Claude Code's own state file: $CLAUDE_CONFIG_DIR/.claude.json, else ~/.claude.json."""
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(base) / ".claude.json" if base else Path.home() / ".claude.json"


def current_plan(account: dict, config: Path) -> str | None:
    """The account's plan as of now: the organization's plan for the same email, else what the CLI said.
    The file is Claude Code's internal state, so any change in its shape falls back to the CLI's answer."""
    reported = account.get("plan")
    try:
        oauth = json.loads(config.read_text(encoding="utf-8-sig")).get("oauthAccount") or {}
    except (OSError, ValueError, AttributeError):
        return reported
    if not isinstance(oauth, dict) or not account.get("email") or oauth.get("emailAddress") != account.get("email"):
        return reported
    plan = _ORG_PLANS.get(str(oauth.get("organizationType") or ""))
    if not plan:
        return reported
    tier = re.search(r"_(\d+)x$", str(oauth.get("organizationRateLimitTier") or ""))
    return f"{plan} {tier.group(1)}x" if plan == "Claude Max" and tier else plan


def configured_model(cwd: Path) -> str | None:
    """The model Claude Code runs when none is passed, in its own order: ANTHROPIC_MODEL, then the
    project's settings, then the user's."""
    if os.environ.get("ANTHROPIC_MODEL"):
        return os.environ["ANTHROPIC_MODEL"]
    user = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    for path in (cwd / ".claude" / "settings.local.json", cwd / ".claude" / "settings.json", user / "settings.json"):
        try:
            model = json.loads(path.read_text(encoding="utf-8")).get("model")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(model, str) and model and model != "default":
            return model
    return None


def context_shape(r: dict) -> dict | None:
    """Claude Code's `get_context_usage` answer, as the chat's card shows it: what fills the context, part by part."""
    window, used = r.get("rawMaxTokens") or r.get("maxTokens"), r.get("totalTokens")
    if not window or not isinstance(used, (int, float)):
        return None
    parts = [{"name": str(c["name"]), "tokens": int(c.get("tokens") or 0), "kind": c.get("kind") or ("deferred" if c.get("isDeferred") else "used")}
             for c in r.get("categories") or [] if c.get("name") and c.get("tokens")]
    memory = [{"path": str(f["path"]), "tokens": int(f.get("tokens") or 0)} for f in (r.get("memoryFiles") or [])[:12] if f.get("path")]
    return {"used": int(used), "window": int(window), "parts": parts, "memory": memory}


def probe(prefix: list[str], cwd: Path, timeout: float) -> dict:
    base = ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
    return control(prefix + base, cwd, timeout, {"subtype": "initialize"})


def control(cmd: list[str], cwd: Path, timeout: float, request: dict, env: dict | None = None) -> dict:
    """Start Claude Code for one control request and nothing else: no message is sent, so no reply is made."""
    proc = subprocess.Popen(cmd, env=env, cwd=str(cwd), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert proc.stdin and proc.stdout
    timer = threading.Timer(timeout, proc.kill)
    timer.start()
    try:
        req = {"type": "control_request", "request_id": "studio-init", "request": request}
        proc.stdin.write((json.dumps(req) + "\n").encode("utf-8"))
        proc.stdin.flush()
        for raw in proc.stdout:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            resp = msg.get("response") or {}
            if msg.get("type") == "control_response" and resp.get("request_id") == "studio-init":
                if resp.get("subtype") != "success":
                    raise RuntimeError(resp.get("error") or f"{request['subtype']} failed")
                return resp.get("response") or {}
        raise RuntimeError(t("Claude Code didn't answer"))
    finally:
        timer.cancel()
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
