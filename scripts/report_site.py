#!/usr/bin/env python3
"""Turns a collected run (runs/<run id>) into a static report site, for GitHub Pages.

    python3 scripts/report_site.py runs/<run id> site/ [--title "Disha"] [--date 2026-12-08]
                                     [--repo owner/name --run-id 123456]

The site keeps what a reader needs: one summary of the issues, one page per persona
with its report and its screenshots, and a link to the run. Screenshots are copied
as compressed JPEGs (the raw PNGs of a map run are tens of MB); a map run, with no
agent and no issues, still shows the screens the robot reached.

Everything is written with no server and no external asset: open site/index.html.
Only the files named in a report or listed under screens_found / blocked are copied,
so an agent's private text the app wrote never leaves results/ by accident.
"""
import argparse
import html
import json
import re
import shutil
import sys
from pathlib import Path

SEVERITY = ("blocker", "major", "minor", "cosmetic")
BADGE = {"blocker": "Blocker", "major": "Major", "minor": "Minor", "cosmetic": "Cosmetic",
         "info": "Info"}
MAX_PERSONA_SCREENS = 24        # a page, not an archive: 24 screenshots per persona
JPEG_WIDTH = 480                # a phone screenshot is readable at this width
JPEG_QUALITY = 78

CSS = """
:root{color-scheme:light dark;--bg:#f6f7f9;--card:#fff;--ink:#15181d;--muted:#5b6472;
--line:#e3e6ea;--accent:#3b5bdb;--blocker:#c92a2a;--major:#e8590c;--minor:#f0a500;--cosmetic:#8c8fa3}
@media (prefers-color-scheme:dark){:root{--bg:#101318;--card:#171b22;--ink:#e8ebf0;
--muted:#9aa3b2;--line:#262c36;--accent:#7c9cff;--blocker:#ff6b6b;--major:#ff9f43;--minor:#ffd43b;--cosmetic:#a0a4b8}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Inter,sans-serif}
main{max-width:1060px;margin:0 auto;padding:28px 18px 60px}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
header h1{margin:0 0 4px;font-size:28px;letter-spacing:-.02em}
.meta{color:var(--muted);margin:0 0 22px;font-size:14px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin:0 0 26px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.stat b{display:block;font-size:24px;letter-spacing:-.02em}
.stat span{color:var(--muted);font-size:12.5px;text-transform:uppercase;letter-spacing:.04em}
h2{font-size:18px;margin:30px 0 12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 18px;margin:0 0 12px}
.card h3{margin:0 0 4px;font-size:16.5px}
.card p{margin:4px 0;color:var(--muted);font-size:13.5px}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
.chip{font-size:12px;border:1px solid var(--line);border-radius:999px;padding:2px 9px;color:var(--muted)}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);
border-radius:12px;overflow:hidden;font-size:14px}
th,td{text-align:left;padding:9px 12px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);background:transparent}
tr:last-child td{border-bottom:0}
.sev{font-size:11.5px;font-weight:600;border-radius:6px;padding:1px 7px;border:1px solid currentColor;white-space:nowrap}
.sev.blocker{color:var(--blocker)}.sev.major{color:var(--major)}.sev.minor{color:var(--minor)}.sev.cosmetic{color:var(--cosmetic)}
.personas{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:12px}
.persona{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:15px 17px;display:block;color:inherit}
.persona:hover{border-color:var(--accent);text-decoration:none}
.persona h3{margin:0 0 3px;font-size:16px}
.persona .goal{color:var(--muted);font-size:13px;margin:6px 0 0}
.gallery{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:10px}
.gallery figure{margin:0;background:var(--card);border:1px solid var(--line);border-radius:12px;overflow:hidden}
.gallery img{display:block;width:100%;height:auto}
.gallery figcaption{font-size:12px;color:var(--muted);padding:6px 9px}
.report{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:6px 20px 14px;overflow-wrap:anywhere}
.report h1{font-size:22px}.report h2{font-size:18px;margin:22px 0 8px}
.report h3{font-size:15.5px;margin:18px 0 6px}
.report code{background:var(--bg);border:1px solid var(--line);border-radius:5px;padding:1px 4px;font-size:13px}
.report ul,.report ol{padding-left:22px}.report li{margin:3px 0}
.report hr{border:0;border-top:1px solid var(--line);margin:22px 0}
.report table{border-radius:10px;margin:12px 0}
.empty{background:var(--card);border:1px dashed var(--line);border-radius:12px;padding:14px 16px;color:var(--muted)}
footer{margin-top:40px;color:var(--muted);font-size:12.5px;border-top:1px solid var(--line);padding-top:14px}
.back{display:inline-block;margin-bottom:14px;font-size:13.5px}
"""


# --- markdown -----------------------------------------------------------------
def inline(text):
    """Escaped text with the inline Markdown of reports: code, bold, italic, links, images."""
    out = html.escape(text, quote=False)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    out = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)", r'<img alt="\1" src="\2">', out)
    out = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r'<a href="\2">\1</a>', out)
    out = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", out)
    out = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<i>\1</i>", out)
    return out


def markdown(text):
    """Headings, lists, tables, rules and paragraphs: enough for report.md and SUMMARY.md."""
    lines = text.replace("\r\n", "\n").split("\n")
    out, i = [], 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            level = len(m.group(1))
            out.append(f"<h{level}>{inline(m.group(2))}</h{level}>")
            i += 1
            continue
        if re.match(r"^(-{3,}|\*{3,})$", stripped):
            out.append("<hr>")
            i += 1
            continue
        if stripped.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            body = [r for r in rows[1:] if not all(re.match(r"^:?-{2,}:?$", c) for c in r if c)]
            out.append("<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % (
                "".join(f"<th>{inline(c)}</th>" for c in rows[0]),
                "".join("<tr>%s</tr>" % "".join(f"<td>{inline(c)}</td>" for c in r) for r in body)))
            continue
        if re.match(r"^([-*+]|\d+[.)])\s+", stripped):
            ordered = stripped[0].isdigit()
            items = []
            while i < len(lines) and re.match(r"^([-*+]|\d+[.)])\s+", lines[i].strip()):
                items.append(re.sub(r"^([-*+]|\d+[.)])\s+", "", lines[i].strip()))
                i += 1
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>" + "".join(f"<li>{inline(t)}</li>" for t in items) + f"</{tag}>")
            continue
        para = []
        while i < len(lines) and lines[i].strip() and not re.match(
                r"^\s*(#{1,6}\s|[-*+]\s|\d+[.)]\s|\||-{3,}$)", lines[i]):
            para.append(lines[i].strip())
            i += 1
        out.append(f"<p>{inline(' '.join(para))}</p>")
    return "\n".join(out)


# --- data ---------------------------------------------------------------------
def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def personas_by_id():
    data = read_json(Path(__file__).resolve().parent.parent / "personas.json")
    return {p["id"]: p for p in data or [] if isinstance(p, dict) and p.get("id")}


def persona_dirs(run_dir):
    """(persona id, results/<persona> folder) for each tester of a collected run."""
    found = []
    for f in sorted(Path(run_dir).glob("*/results/*/findings.json")):
        found.append((f.parent.name, f.parent))
    return found


def issues_of(folder):
    data = read_json(folder / "findings.json") or {}
    issues = data.get("issues") if isinstance(data.get("issues"), list) else []
    clean = []
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        severity = str(issue.get("severity", "minor")).lower()
        if severity not in SEVERITY and severity != "info":
            severity = "minor"
        screens = issue.get("screens") or ([issue["screen"]] if issue.get("screen") else [])
        clean.append({"title": str(issue.get("title") or "Untitled issue"), "severity": severity,
                      "screen": str(issue.get("screen") or ""),
                      "screens": [str(s) for s in screens]})
    clean.sort(key=lambda x: SEVERITY.index(x["severity"]) if x["severity"] in SEVERITY else 99)
    return data, clean


def mention(value, patterns):
    """True when a report text names one of the given screenshot patterns."""
    return any(re.search(r"(?<![\w/])" + re.escape(p) + r"(?![\w])", value) for p in patterns)


def screenshot_files(folder, data, issues):
    """The screenshots a report talks about, in reading order, as (relative path, caption)."""
    picked = []

    def add(path, caption):
        if path not in [p for p, _ in picked]:
            picked.append((path, caption))

    # A map run lists its screens: "map-01/23". Keep the first screen of each group.
    for group in data.get("screens_found") or []:
        screens = group.get("screens") if isinstance(group, dict) else None
        if isinstance(screens, list) and screens:
            add(Path(str(screens[0]) + ".png"), str(group.get("name") or Path(str(screens[0])).parent.name))
    for blocked in data.get("blocked") or []:
        for screen in (blocked.get("screens") or [])[:1]:
            add(Path(str(screen) + ".png"), "Blocked at: " + str(blocked.get("name") or "a form"))
    # An agent names its screenshots in the report ("03", "Screenshots 03, 04"): show those.
    report = folder / "report.md"
    if report.is_file():
        text = report.read_text(encoding="utf-8", errors="replace")
        for png in sorted(folder.glob("*.png")):
            if mention(text, [png.stem, png.name]):
                add(Path(png.name), f"Screen {png.stem}")
    if not picked:     # nothing named: the first agent screenshots, or the map's first screens
        for png in sorted(folder.glob("*.png"))[:MAX_PERSONA_SCREENS]:
            add(Path(png.name), f"Screen {png.stem}")
        if not picked:
            for png in sorted(folder.glob("map-*/*.png"))[:MAX_PERSONA_SCREENS]:
                add(Path(png.relative_to(folder)), png.parent.name)
    return picked[:MAX_PERSONA_SCREENS]


def copy_screenshot(src, dest):
    """PNG to a small JPEG (Pillow); keep the PNG when Pillow is missing or fails."""
    try:
        from PIL import Image
        with Image.open(src) as image:
            image = image.convert("RGB")
            if image.width > JPEG_WIDTH:
                image = image.resize((JPEG_WIDTH, round(image.height * JPEG_WIDTH / image.width)))
            dest = dest.with_suffix(".jpg")
            image.save(dest, "JPEG", quality=JPEG_QUALITY, optimize=True)
            return dest
    except Exception:
        pass
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    return dest


def phone_line(persona, run_dir):
    device = (persona or {}).get("device") or {}
    bits = [device.get("name") or "", (persona or {}).get("locale") or ""]
    # personas.json sometimes already says "200% font" in the device name
    if device.get("font_scale") and float(device["font_scale"]) != 1.0 and "%" not in bits[0]:
        bits.append(f"text x{device['font_scale']}")
    if device.get("theme"):
        bits.append(str(device["theme"]))
    return " · ".join(b for b in bits if b)


# --- pages --------------------------------------------------------------------
def page(title, body, depth=0):
    root = "../" if depth else ""
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><style>{CSS}</style>
<main>{body}</main><footer>Made with <a href="https://github.com/pierridotite/mobile-agent-testers">mobile-agent-testers</a>:
AI testers on real phones, run on GitHub Actions. Reports are written by a model and may be wrong;
check each screenshot before filing an issue.</footer></html>"""


def build(run_dir, out_dir, title=None, date=None, repo=None, run_id=None):
    run_dir, out = Path(run_dir), Path(out_dir)
    if not run_dir.is_dir():
        raise SystemExit(f"{run_dir} is not a folder")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    people = personas_by_id()
    entries = []
    for name, folder in persona_dirs(run_dir):
        data, issues = issues_of(folder)
        persona = people.get(name)
        shots = []
        for index, (relative, caption) in enumerate(screenshot_files(folder, data, issues), 1):
            src = folder / relative
            if not src.is_file():
                continue
            dest = copy_screenshot(src, out / "assets" / name / f"{index:02d}")
            shots.append((dest.relative_to(out).as_posix(), caption))
        report = folder / "report.md"
        report_text = report.read_text(encoding="utf-8", errors="replace") if report.is_file() else ""
        (out / "files" / name).mkdir(parents=True, exist_ok=True)
        if report.is_file():
            shutil.copyfile(report, out / "files" / name / "report.md")
        if (folder / "findings.json").is_file():
            shutil.copyfile(folder / "findings.json", out / "files" / name / "findings.json")
        entries.append({"name": name, "persona": persona, "data": data, "issues": issues,
                        "shots": shots, "report": report_text,
                        "score": data.get("score"), "mode": str(data.get("mode") or "agent")})

    # Issues shared by several personas: one row, one chip per persona.
    merged = {}
    for entry in entries:
        for issue in entry["issues"]:
            key = issue["title"].strip().lower()
            row = merged.setdefault(key, {"title": issue["title"], "severity": issue["severity"],
                                          "screen": issue["screen"], "people": []})
            if SEVERITY.index(issue["severity"]) < SEVERITY.index(row["severity"]):
                row["severity"] = issue["severity"]
            row["people"].append(entry["name"])
    rows = sorted(merged.values(), key=lambda r: (SEVERITY.index(r["severity"]), r["title"]))

    app = title or "Agent testers"
    meta = " · ".join(b for b in [
        f"Run {run_id}" if run_id else "", date or "",
        f'<a href="https://github.com/{repo}/actions/runs/{run_id}">GitHub Actions</a>' if repo and run_id else "",
    ] if b)
    screens = sum(len(entry["shots"]) for entry in entries)
    map_only = entries and all(entry["mode"] == "map" for entry in entries)
    what = ("Robot map, no model: screen crawl only, no issue reports" if map_only
            else f"{len(rows)} issue{'s' if len(rows) != 1 else ''} across {len(entries)} persona"
                 f"{'s' if len(entries) != 1 else ''}")

    body = [f"<header><h1>{html.escape(app)}</h1><p class='meta'>{meta}</p></header>",
            "<section class='stats'>"]
    for value, label in [(len(entries), "personas"), (len(rows), "issues"),
                         (screens, "screenshots"),
                         (sum(len(e["issues"]) for e in entries), "reports")]:
        body.append(f"<div class='stat'><b>{value}</b><span>{label}</span></div>")
    body.append("</section>")
    if map_only:
        body.append("<p class='empty'>These runs used <b>map: robot</b>: the phone crawled the app "
                    "with no model and no API key, so there are no agent reports yet. The screens it "
                    "reached are on each persona page. Run the workflow with an agent (map: none) and "
                    "a model token for written bug reports.</p>")

    body.append("<h2>Issues</h2>")
    if rows:
        body.append("<table><thead><tr><th>Severity</th><th>Issue</th><th>Screen</th><th>Found by</th>"
                    "</tr></thead><tbody>")
        for row in rows:
            people = ", ".join(f"<a href='{name}.html'>{html.escape(name)}</a>" for name in row["people"])
            body.append(f"<tr><td><span class='sev {row['severity']}'>{BADGE.get(row['severity'], row['severity'])}</span></td>"
                        f"<td>{html.escape(row['title'])}</td><td>{html.escape(row['screen'])}</td><td>{people}</td></tr>")
        body.append("</tbody></table>")
    else:
        body.append("<p class='empty'>No issue reports in these artifacts. "
                    + ("This run mapped screens without an agent." if map_only else
                       "The agent wrote no findings.json, or every persona passed its goal.") + "</p>")

    body.append("<h2>Personas</h2><div class='personas'>")
    for entry in entries:
        persona = entry["persona"] or {}
        score = entry["score"]
        extra = [f"{len(entry['issues'])} issue{'s' if len(entry['issues']) != 1 else ''}"]
        if score not in (None, ""):
            extra.append(f"score {score}/10")
        if entry["mode"] == "map":
            found = len(entry["data"].get("screens_found") or [])
            extra = [f"{found} screen{'s' if found != 1 else ''} mapped (no model)"]
        body.append(
            f"<a class='persona' href='{entry['name']}.html'><h3>{html.escape(str(persona.get('profile', entry['name'])).split(',')[0])}"
            f"<span class='chip'>{html.escape(entry['name'])}</span></h3>"
            f"<p>{html.escape(phone_line(persona, run_dir))}</p>"
            f"<p>{html.escape(str(persona.get('goal', '')))}</p>"
            f"<div class='chips'>" + "".join(f"<span class='chip'>{html.escape(x)}</span>" for x in extra) + "</div></a>")
    body.append("</div>")
    (out / "index.html").write_text(page(f"{app} — report", "\n".join(body)), encoding="utf-8")

    for entry in entries:
        persona = entry["persona"] or {}
        name = entry["name"]
        head = [f"<a class='back' href='index.html'>← All personas</a>",
                f"<header><h1>{html.escape(name)}</h1><p class='meta'>{html.escape(phone_line(persona, run_dir))}</p></header>",
                f"<p>{html.escape(str(persona.get('goal', '')))}</p>"]
        if entry["score"] not in (None, ""):
            head.append(f"<p class='meta'>Score {html.escape(str(entry['score']))}/10</p>")
        if entry["issues"]:
            head.append("<h2>Issues</h2>")
            for issue in entry["issues"]:
                head.append(f"<div class='card'><h3><span class='sev {issue['severity']}'>{BADGE.get(issue['severity'], issue['severity'])}</span> "
                            f"{html.escape(issue['title'])}</h3>"
                            f"<p>{html.escape(issue['screen'])}"
                            + (f" · screens {html.escape(', '.join(issue['screens']))}" if issue['screens'] else "")
                            + "</p></div>")
        if entry["report"]:
            head.append("<h2>Report</h2><article class='report'>" + markdown(entry["report"]) + "</article>")
        if entry["shots"]:
            head.append(f"<h2>Screenshots ({len(entry['shots'])})</h2><div class='gallery'>")
            for src, caption in entry["shots"]:
                head.append(f"<figure><a href='../{src}'><img src='../{src}' alt='{html.escape(caption)}' loading='lazy'></a>"
                            f"<figcaption>{html.escape(caption)}</figcaption></figure>")
            head.append("</div>")
        if entry["mode"] == "map":
            data = entry["data"]
            head.append(f"<p class='meta'>Robot map: {data.get('taps', '?')} taps, {data.get('starts', '?')} app starts, "
                        f"{data.get('seconds', '?')} s. It stops at forms it cannot pass and never uses a model.</p>")
        (out / f"{name}.html").write_text(page(f"{name} — {app}", "\n".join(head), depth=1), encoding="utf-8")

    manifest = {"app": app, "date": date, "repo": repo, "run_id": run_id, "personas": [
        {"name": e["name"], "mode": e["mode"], "issues": len(e["issues"]), "screenshots": len(e["shots"])}
        for e in entries]}
    (out / "site.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Site written to {out}: {len(entries)} personas, {len(rows)} issues")
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("run", help="a collected run folder: runs/<run id>")
    parser.add_argument("out", help="output folder for the static site")
    parser.add_argument("--title", help="app name shown on the site")
    parser.add_argument("--date", help="run date, YYYY-MM-DD")
    parser.add_argument("--repo", help="owner/name, to link the run")
    parser.add_argument("--run-id", help="the GitHub Actions run id, to link the run")
    args = parser.parse_args(argv)
    build(args.run, args.out, args.title, args.date, args.repo, args.run_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
