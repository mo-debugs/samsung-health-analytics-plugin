"""The dashboard's words (headline + three actions) without a long Claude conversation.

Every number is computed in Python. Two ways to turn them into words:

- `auto_story`: a fixed template. Zero tokens; good enough for an unattended monthly refresh.
- `claude_story`: one headless `claude -p` call that sees only `brief()` (about 1 KB of
  aggregates), with no tools, no MCP servers and a short system prompt. A few thousand
  tokens on a small model, instead of a full agent session reading the whole payload.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess

from . import analytics as an

CLOCK = {"bedtime_h", "wake_h"}
STORY_SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "subtitle": {"type": "string"},
        "actions": {
            "type": "array", "minItems": 3, "maxItems": 3,
            "items": {"type": "object", "properties": {k: {"type": "string"} for k in ("title", "detail", "metric", "target")},
                      "required": ["title", "detail", "metric", "target"]},
        },
        "travel_note": {"type": "string"},
    },
    "required": ["headline", "subtitle", "actions"],
}
SYSTEM = (
    "You write the words for a personal Samsung Health dashboard from a JSON brief of aggregates. "
    "Reply with JSON only. headline: one sentence, at most 16 words, the most important finding with its number. "
    "subtitle: one sentence naming the two periods compared (home days only). "
    "actions: exactly 3 of {title, detail, metric, target}; each cites a number from the brief, says what to change "
    "in the next 30 days and sets a measurable target; metric is a key from the brief. Ignore changes with |d| < 0.2. "
    "travel_note: one sentence on travel if trips > 0. Wellness patterns only: never diagnose or name conditions. "
    "Use only numbers that appear in the brief."
)



def _lower(label: str) -> str:
    """'Sleeping HRV' -> 'sleeping HRV': lower-case the words, keep acronyms."""
    return " ".join(w if w.isupper() and len(w) > 1 else w.lower() for w in label.split())

def _fmt(metric: str, v: float | None) -> str:
    if v is None:
        return "n/a"
    if metric in CLOCK:
        return an.fmt_clock(v)
    return f"{v:,.0f}" if abs(v) >= 100 else f"{v:.1f}"


def brief(payload: dict) -> dict:
    """The smallest summary that still supports a good story. Feed this to a model, not the payload."""
    cmp = payload["compare"]
    a, b = cmp["a"], cmp["b"]
    metrics = {}
    for m in cmp["metrics"]:
        if m[a]["mean"] is None or m[b]["mean"] is None:
            continue
        metrics[m["metric"]] = {"label": m["label"], "unit": m["unit"], "better": m["better"],
                                a: _fmt(m["metric"], m[a]["mean"]), b: _fmt(m["metric"], m[b]["mean"]),
                                "delta_pct": m["delta_pct"], "d": m["effect_size_d"], "verdict": m["verdict"]}
    t = payload["trips"]
    last = payload["signals"].get("last_month_vs_3m")
    return {
        "periods": [a, b],
        "home_days": {d["period"]: d.get("home_days", d.get("days")) for d in cmp.get("days", [])},
        "metrics": metrics,
        "last_month_vs_prior_3": last and {"month": last["month"], **{k: v["pct"] for k, v in last["metrics"].items()}},
        "peak_step_hour": payload["signals"]["peak_hour"],
        "trips": len(t["trips"]), "away_days": t["away_days"],
    }


def _ranked(cmp: dict, good: bool) -> list[dict]:
    word = "improvement" if good else "decline"
    rows = [m for m in cmp["metrics"] if m["verdict"] and m["verdict"].endswith(word) and m["metric"] in an.METRICS]
    return sorted(rows, key=lambda m: abs(m["effect_size_d"]), reverse=True)


def auto_story(payload: dict) -> dict:
    """Template story: headline from the biggest change, actions from the biggest declines, then wins to keep."""
    cmp = payload["compare"]
    a, b = cmp["a"], cmp["b"]
    declines, wins = _ranked(cmp, False), _ranked(cmp, True)
    top = max(declines[:1] + wins[:1], key=lambda m: abs(m["effect_size_d"]), default=None)
    if top:
        k = top["metric"]
        change = f"{abs(top['delta_pct']):.0f}% {'higher' if top['delta'] > 0 else 'lower'}" if k not in CLOCK and top["delta_pct"] is not None \
            else f"{_fmt(k, top[b]['mean'])} vs {_fmt(k, top[a]['mean'])}"
        headline = f"{top['label']}: {change} in {b} than {a}."
    else:
        headline = f"No real change between {a} and {b}."
    actions = []
    for m in declines:
        k = m["metric"]
        actions.append({"title": f"Win back your {_lower(m['label'])}", "metric": k, "target": _fmt(k, m[a]["mean"]),
                        "detail": f"{m['label']} averaged {_fmt(k, m[b]['mean'])} in {b}, against {_fmt(k, m[a]['mean'])} in {a}. "
                                  f"Aim to get back to {_fmt(k, m[a]['mean'])} over the next 30 days."})
    for m in wins:
        k = m["metric"]
        actions.append({"title": f"Keep your {_lower(m['label'])}", "metric": k, "target": _fmt(k, m[b]["mean"]),
                        "detail": f"{m['label']} improved to {_fmt(k, m[b]['mean'])} from {_fmt(k, m[a]['mean'])}. Hold it there for the next 30 days."})
    t = payload["trips"]
    story = {"headline": headline, "subtitle": f"{a} vs {b}, home days only.", "actions": actions[:3]}
    if t["trips"]:
        story["travel_note"] = f"{len(t['trips'])} trips detected from your phone's timezone, {t['away_days']} days away. Travel days are left out of the comparison."
    return story


def claude_story(payload: dict, model: str | None = None, timeout: int = 180) -> dict:
    """One small headless Claude call: brief in, story JSON out. Raises RuntimeError on any failure."""
    exe = shutil.which("claude")
    if not exe:
        raise RuntimeError("the `claude` CLI is not on PATH")
    cmd = [exe, "-p", "--model", model or os.environ.get("SHEALTH_STORY_MODEL", "haiku"),
           "--tools", "", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
           "--system-prompt", SYSTEM, "--output-format", "json", "--json-schema", json.dumps(STORY_SCHEMA)]
    prompt = "Brief:\n" + json.dumps(brief(payload), separators=(",", ":"))
    env = {**os.environ, "SHEALTH_HOOK_OFF": "1"}  # the plugin's own session hook stays quiet in this call
    try:
        done = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, env=env)
        out = json.loads(done.stdout)
    except (subprocess.TimeoutExpired, json.JSONDecodeError) as e:
        raise RuntimeError(f"claude -p failed: {e}") from e
    if done.returncode or out.get("is_error"):
        raise RuntimeError(f"claude -p failed: {out.get('result') or done.stderr.strip()[:300]}")
    story = out.get("structured_output") or json.loads(out.get("result", "").strip().removeprefix("```json").removesuffix("```"))
    return {k: v for k, v in story.items() if k in STORY_SCHEMA["properties"]}
