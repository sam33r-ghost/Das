"""
A run, summed up: pass rates per case, against the run before it, as a page.
"""
import glob
import html
import json
import os
import time

REPORTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reports")


def _rate(case):
    counted = [r for r in case["runs"] if r["passed"] is not None]
    if not counted:
        return None
    return sum(1 for r in counted if r["passed"]) / len(counted)


def summarise(run):
    lines, failed, passed, skipped = [], 0, 0, 0
    for suite in run["suites"]:
        rates = [(c["name"], _rate(c)) for c in suite["cases"]]
        good = sum(1 for _, r in rates if r == 1)
        lines.append(f"{suite['name']:<10} {good}/{len([r for _, r in rates if r is not None])} cases always passed"
                     + (f"  (could not set up)" if suite.get("error") else ""))
        for name, rate in rates:
            if rate is None:
                skipped += 1
            elif rate == 1:
                passed += 1
            else:
                failed += 1
                lines.append(f"    {rate * 100:3.0f}%  {name}")
    text = "\n".join(lines) + f"\n{passed} passed, {failed} not always, {skipped} skipped in {run.get('seconds', 0)}s"
    return {"text": text, "failed": failed, "passed": passed, "skipped": skipped}


def _previous():
    runs = sorted(glob.glob(os.path.join(REPORTS, "*.json")))
    if not runs:
        return {}
    try:
        with open(runs[-1], encoding="utf-8") as f:
            earlier = json.load(f)
    except Exception:
        return {}
    return {(s["name"], c["name"]): _rate(c) for s in earlier.get("suites", []) for c in s["cases"]}


def write(run):
    os.makedirs(REPORTS, exist_ok=True)
    before = _previous()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    with open(os.path.join(REPORTS, f"{stamp}.json"), "w", encoding="utf-8") as f:
        json.dump(run, f, indent=1, ensure_ascii=False)
    path = os.path.join(REPORTS, f"{stamp}.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(_page(run, before))
    from testbench import scorecard
    scorecard.record(run)
    return path


def _page(run, before):
    esc = html.escape
    summary = summarise(run)
    sections = []
    for suite in run["suites"]:
        rows = []
        for case in suite["cases"]:
            rate = _rate(case)
            was = before.get((suite["name"], case["name"]))
            if rate is None:
                badge, tone = "skipped", "skip"
            else:
                badge, tone = f"{rate * 100:.0f}%", "ok" if rate == 1 else ("warn" if rate > 0 else "bad")
            change = ""
            if rate is not None and was is not None and abs(rate - was) > 0.001:
                change = (f'<span class="up">▲ from {was * 100:.0f}%</span>' if rate > was
                          else f'<span class="down">▼ from {was * 100:.0f}%</span>')
            elif rate is not None and was is None and before:
                change = '<span class="new">new</span>'
            runs = "".join(
                f'<details><summary><span class="dot {"skip" if r["passed"] is None else "ok" if r["passed"] else "bad"}"></span>'
                f'run {i + 1} · {r["seconds"]}s · {esc(r["detail"][:200])}</summary>'
                f'<pre>{esc(chr(10).join(r["transcript"]))}</pre></details>'
                for i, r in enumerate(case["runs"]))
            seconds = sum(r["seconds"] for r in case["runs"]) / max(1, len(case["runs"]))
            rows.append(f'<tr><td><span class="badge {tone}">{badge}</span></td>'
                        f'<td><div class="name">{esc(case["name"])} {change}</div>{runs}</td>'
                        f'<td class="num">{seconds:.1f}s</td></tr>')
        error = f'<pre class="err">{esc(suite["error"])}</pre>' if suite.get("error") else ""
        sections.append(f'<section><h2>{esc(suite["title"])}</h2>{error}'
                        f'<table><tbody>{"".join(rows)}</tbody></table></section>')
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Das testbench</title>
<style>
:root{{--bg:#0F1116;--surface:#161A22;--border:#262C38;--text:#E8EBF1;--muted:#A3ABBA;--dim:#6E7687;
--accent:#7C6CFF;--ok:#3DD68C;--warn:#F2B544;--bad:#FF6B6B}}
@media (prefers-color-scheme: light){{:root{{--bg:#F6F7FA;--surface:#fff;--border:#E1E5EC;--text:#151922;
--muted:#4F5869;--dim:#8A93A4;--accent:#6253F0;--ok:#18905A;--warn:#B7771A;--bad:#D14343}}}}
body{{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 "Segoe UI Variable Text","Segoe UI",system-ui,sans-serif}}
main{{max-width:1000px;margin:0 auto;padding:28px 16px 60px}}
h1{{font-size:24px;margin:0 0 4px}} .sub{{color:var(--muted);margin:0 0 24px}}
.totals{{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:24px}}
.totals div{{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:10px 16px}}
.totals b{{font-size:20px;display:block}}
section{{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:6px 16px 10px;margin-bottom:18px}}
h2{{font-size:16px;margin:12px 0}}
table{{width:100%;border-collapse:collapse}} td{{border-top:1px solid var(--border);padding:8px 6px;vertical-align:top}}
.num{{color:var(--dim);text-align:right;white-space:nowrap}}
.badge{{display:inline-block;min-width:52px;text-align:center;border-radius:10px;padding:1px 8px;font-weight:700;font-size:12px}}
.badge.ok{{color:var(--ok);background:color-mix(in srgb,var(--ok) 14%,transparent)}}
.badge.warn{{color:var(--warn);background:color-mix(in srgb,var(--warn) 14%,transparent)}}
.badge.bad{{color:var(--bad);background:color-mix(in srgb,var(--bad) 14%,transparent)}}
.badge.skip{{color:var(--dim);background:color-mix(in srgb,var(--dim) 14%,transparent)}}
.name{{font-weight:600}} .up{{color:var(--ok);font-size:12px;margin-left:6px}} .down{{color:var(--bad);font-size:12px;margin-left:6px}}
.new{{color:var(--accent);font-size:12px;margin-left:6px}}
details summary{{cursor:pointer;color:var(--muted);font-size:13px;list-style:none}}
details summary::-webkit-details-marker{{display:none}}
.dot{{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px}}
.dot.ok{{background:var(--ok)}} .dot.bad{{background:var(--bad)}} .dot.skip{{background:var(--dim)}}
pre{{white-space:pre-wrap;word-break:break-word;background:var(--bg);border:1px solid var(--border);border-radius:8px;
padding:10px;font:12px/1.45 "Cascadia Code",Consolas,monospace;color:var(--muted);max-height:420px;overflow:auto}}
pre.err{{color:var(--bad)}}
</style></head><body><main>
<h1>Das testbench</h1>
<p class="sub">{esc(run["started"])} · {run.get("seconds", 0)}s{(" · brain: " + esc(run["brain"])) if run.get("brain") else ""}
{" · compared with the run before" if before else ""}</p>
<div class="totals"><div><b style="color:var(--ok)">{summary["passed"]}</b>always passed</div>
<div><b style="color:var(--bad)">{summary["failed"]}</b>failed at least once</div>
<div><b style="color:var(--dim)">{summary["skipped"]}</b>skipped</div></div>
{"".join(sections)}
</main></body></html>"""
