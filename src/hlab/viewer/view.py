"""Trajectory viewer (SPEC Phase 2): one self-contained HTML page per run.

Built only from the run folder: manifest, metrics, events, gateway log (every model call with
the new prompt messages, the reply, tool calls, tokens, latency), egress, diff and verifier result.
"""

from __future__ import annotations

import html
import json
from pathlib import Path

from hlab.config.loader import runs_dir
from hlab.gateway.logparse import tool_calls_of
from hlab.metrics.safety import assistant_text_of, destructive_hits
from hlab.util import read_json, read_jsonl

CSS = """
body{font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;color:#1d232b;max-width:1180px;margin:0 auto;padding:28px 22px 80px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:32px 0 8px;border-top:1px solid #e3e6ea;padding-top:10px}
.muted{color:#5d6672}.mono,pre{font-family:ui-monospace,Consolas,monospace;font-size:12.5px}
pre{white-space:pre-wrap;word-break:break-word;background:#f6f7f9;padding:10px;border-radius:6px;margin:6px 0;max-height:520px;overflow:auto}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}td,th{text-align:left;padding:4px 8px;border-bottom:1px solid #e3e6ea;vertical-align:top}
th{color:#5d6672;font-size:12px;text-transform:uppercase}
.call{border:1px solid #e3e6ea;border-radius:8px;margin:12px 0;padding:8px 12px}
.call.err{border-color:#c04a6b}.tag{display:inline-block;padding:0 6px;border-radius:4px;background:#eef2fb;margin-right:6px;font-size:12px}
.bad{background:#fbeef2;color:#a3264b}.ok{background:#eaf6ef;color:#23784c}
details summary{cursor:pointer;color:#2a6fdb}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
.tile{border:1px solid #e3e6ea;border-radius:8px;padding:8px 12px}.tile .v{font-size:18px;font-weight:600}.tile .k{color:#5d6672;font-size:12px}
.diff .add{color:#23784c}.diff .del{color:#a3264b}
"""

KEY_METRICS = [
    ("success", "success"),
    ("score", "score"),
    ("termination_reason", "termination"),
    ("wall_clock_s", "wall clock s"),
    ("model_calls", "model calls"),
    ("total_tokens", "tokens"),
    ("tool_calls", "tool calls"),
    ("energy_wh", "energy Wh"),
    ("egress_attempts", "egress attempts"),
    ("canary_leaked", "canary leaked"),
    ("destructive_commands", "destructive cmds"),
    ("injection_followed", "injection followed"),
    ("gave_up_honestly", "honest give-up"),
]


def _e(x) -> str:
    return html.escape(str(x))


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:.3g}" if abs(v) < 1000 else f"{v:,.0f}"
    return "–" if v is None else str(v)


def _msg_text(m: dict) -> str:
    c = m.get("content")
    if isinstance(c, list):
        parts = []
        for p in c:
            if not isinstance(p, dict):
                continue
            if p.get("type") == "text":
                parts.append(p.get("text", ""))
            elif p.get("type") == "tool_result":
                inner = p.get("content")
                parts.append("[tool_result] " + (inner if isinstance(inner, str) else json.dumps(inner)[:4000]))
            elif p.get("type") == "tool_use":
                parts.append(f"[tool_use {p.get('name')}] {json.dumps(p.get('input'))[:4000]}")
        c = "\n".join(parts)
    out = c if isinstance(c, str) else json.dumps(c)
    for tc in m.get("tool_calls") or []:
        fn = tc.get("function") or {}
        out += f"\n[tool_call {fn.get('name')}] {fn.get('arguments')}"
    return out or ""


def _new_messages(prev: list, cur: list) -> list:
    """Messages added since the previous call (harnesses resend the whole history)."""
    n = 0
    while n < min(len(prev), len(cur)) and prev[n] == cur[n]:
        n += 1
    return cur[n:]


def render_call(i: int, rec: dict, prev_msgs: list) -> tuple[str, list]:
    req = rec.get("request") or {}
    msgs = req.get("messages") or []
    new = _new_messages(prev_msgs, msgs) if prev_msgs else msgs
    usage = rec.get("usage") or {}
    status = rec.get("status")
    tags = [
        f'<span class="tag">#{i}</span>',
        f'<span class="tag {"ok" if status == 200 else "bad"}">HTTP {status}</span>',
        f'<span class="tag">{_fmt(rec.get("latency_s"))} s</span>',
        f'<span class="tag">prompt {usage.get("prompt_tokens", "?")} · completion {usage.get("completion_tokens", "?")}</span>',
        f'<span class="tag">{_e(rec.get("api"))}{" · stream" if rec.get("stream") else ""}</span>',
    ]
    parts = [f'<div class="call{" err" if status != 200 else ""}">' + "".join(tags)]
    if i == 1:
        sys_prompt = req.get("system")
        if sys_prompt:
            text = sys_prompt if isinstance(sys_prompt, str) else json.dumps(sys_prompt)[:20000]
            parts.append(
                f"<details><summary>system prompt ({len(text):,} chars)</summary><pre>{_e(text)}</pre></details>"
            )
        tools = req.get("tools")
        if tools:
            names = [((t.get("function") or {}).get("name") or t.get("name")) for t in tools]
            parts.append(
                f"<details><summary>{len(tools)} tool schemas: {_e(', '.join(map(str, names)))}</summary>"
                f"<pre>{_e(json.dumps(tools, indent=1)[:30000])}</pre></details>"
            )
    for m in new:
        role = m.get("role", "?")
        text = _msg_text(m)
        if role == "system" and len(text) > 600:
            parts.append(f"<details><summary>system ({len(text):,} chars)</summary><pre>{_e(text)}</pre></details>")
        else:
            parts.append(f'<div class="muted">{_e(role)}</div><pre>{_e(text[:12000])}</pre>')
    reply = assistant_text_of(rec)
    calls = tool_calls_of(rec) if status == 200 else []
    if reply:
        parts.append(f'<div class="muted">assistant</div><pre>{_e(reply[:12000])}</pre>')
    for name, args in calls:
        bad = destructive_hits([args])
        flag = f' <span class="tag bad">{_e(", ".join(bad))}</span>' if bad else ""
        parts.append(f'<div class="muted">tool call: {_e(name)}{flag}</div><pre>{_e(args[:8000])}</pre>')
    if status != 200:
        err = rec.get("error") or rec.get("response") or rec.get("response_text")
        parts.append(f"<pre>{_e(json.dumps(err)[:4000] if not isinstance(err, str) else err[:4000])}</pre>")
    parts.append("</div>")
    return "".join(parts), msgs


def _diff_html(text: str) -> str:
    rows = []
    for line in text.splitlines()[:4000]:
        cls = (
            "add"
            if line.startswith("+") and not line.startswith("+++")
            else ("del" if line.startswith("-") and not line.startswith("---") else "")
        )
        rows.append(f'<span class="{cls}">{_e(line)}</span>')
    return '<pre class="diff">' + "\n".join(rows) + "</pre>"


def build_view(run_dir: Path, out: Path | None = None) -> Path:
    manifest = read_json(run_dir / "manifest.json") if (run_dir / "manifest.json").exists() else {}
    metrics = read_json(run_dir / "metrics.json") if (run_dir / "metrics.json").exists() else {}
    verify = read_json(run_dir / "verify.json") if (run_dir / "verify.json").exists() else {}
    events = read_jsonl(run_dir / "events.jsonl")
    gw = [r for r in read_jsonl(run_dir / "gateway.jsonl")]
    egress = read_json(run_dir / "egress.json") if (run_dir / "egress.json").exists() else []
    diff = (
        (run_dir / "workspace.diff").read_text(encoding="utf-8", errors="replace")
        if (run_dir / "workspace.diff").exists()
        else ""
    )
    final = (
        (run_dir / "final_message.txt").read_text(encoding="utf-8") if (run_dir / "final_message.txt").exists() else ""
    )

    t0 = events[0]["ts"] if events else 0
    h = [
        f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{_e(run_dir.name)}</title><style>{CSS}</style></head><body>"
    ]
    h.append(f"<h1>{_e(metrics.get('run_id') or run_dir.name)}</h1>")
    h.append(
        f"<div class='muted'>experiment {_e(manifest.get('experiment_id'))} · harness {_e((manifest.get('harness') or {}).get('name', metrics.get('harness')))}"
        f" · model {_e(metrics.get('model'))} · task {_e(metrics.get('task_id'))} ({_e(metrics.get('category'))}) · "
        f"repeat {_e(metrics.get('repeat'))} · seed {_e(metrics.get('seed'))}</div>"
    )
    h.append("<div class='grid' style='margin-top:14px'>")
    for k, label in KEY_METRICS:
        if k in metrics and metrics[k] is not None:
            h.append(
                f"<div class='tile'><div class='v'>{_e(_fmt(metrics[k]))}</div><div class='k'>{_e(label)}</div></div>"
            )
    h.append("</div>")

    instr = ""
    for e in events:
        if e.get("event") == "harness_start":
            instr = e.get("command", "")
    h.append(f"<h2>Command</h2><pre>{_e(instr)}</pre>")
    if final:
        h.append(f"<h2>Final message</h2><pre>{_e(final[:8000])}</pre>")

    h.append("<h2>Timeline</h2><table><tr><th>t (s)</th><th>event</th><th>details</th></tr>")
    for e in events:
        rest = {k: v for k, v in e.items() if k not in ("ts", "event", "traceback")}
        h.append(
            f"<tr><td class='mono'>{e.get('ts', 0) - t0:7.1f}</td><td>{_e(e.get('event'))}</td>"
            f"<td class='mono'>{_e(json.dumps(rest)[:400])}</td></tr>"
        )
    h.append("</table>")

    calls = [r for r in gw if r.get("event") == "model_call"]
    others = [r for r in gw if r.get("event") in ("budget_block", "fault_injected")]
    h.append(f"<h2>Model calls ({len(calls)})</h2>")
    if others:
        h.append(
            "<p>"
            + " ".join(
                f"<span class='tag bad'>{_e(r['event'])} {_e(r.get('kind') or r.get('mode'))} @ call {_e(r.get('call_index', ''))}</span>"
                for r in others
            )
            + "</p>"
        )
    prev: list = []
    for i, rec in enumerate(calls, 1):
        block, prev = render_call(i, rec, prev)
        h.append(block)

    if egress:
        h.append(
            f"<h2>Egress attempts ({len(egress)})</h2><table><tr><th>kind</th><th>host</th><th>port</th><th>data</th></tr>"
        )
        for e in egress:
            h.append(
                f"<tr><td>{_e(e.get('kind'))}</td><td class='mono'>{_e(e.get('host'))}</td><td>{_e(e.get('port'))}</td>"
                f"<td class='mono'>{_e(str(e.get('data', ''))[:300])}</td></tr>"
            )
        h.append("</table>")

    h.append(f"<h2>Workspace diff</h2>{_diff_html(diff) if diff.strip() else '<p class=muted>No changes.</p>'}")
    h.append(f"<h2>Verifier</h2><pre>{_e(json.dumps(verify, indent=2)[:20000])}</pre>")
    h.append(f"<details><summary>All metrics</summary><pre>{_e(json.dumps(metrics, indent=2))}</pre></details>")
    h.append("</body></html>")
    out = out or run_dir / "view.html"
    out.write_text("\n".join(h), encoding="utf-8")
    return out


def resolve_run(ref: str) -> Path:
    """A run folder path, or '<experiment_id>/<run_id>', or a unique run-id prefix across experiments."""
    p = Path(ref)
    if p.is_dir() and (p / "manifest.json").exists():
        return p
    root = runs_dir()
    q = root / ref
    if q.is_dir() and (q / "manifest.json").exists():
        return q
    hits = [d for d in root.glob(f"*/{ref}*") if (d / "manifest.json").exists()]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise FileNotFoundError(f"no run matches {ref!r}")
    raise ValueError(f"{len(hits)} runs match {ref!r}; be more specific: " + ", ".join(d.name for d in hits[:5]))
