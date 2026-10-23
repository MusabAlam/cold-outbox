"""generate-leads: find businesses that need website / branding / design work, with proof.

    python generate_leads.py dentist "Boise, ID"
    python generate_leads.py "real estate" "Dubai" "Lahore" --limit 80
    python generate_leads.py --urls my_sites.txt
    python generate_leads.py --list-niches
    python generate_leads.py --apply-review <run folder>     (used by the /generate-leads Claude command)

Free sources only (OpenStreetMap, DuckDuckGo, public RDAP). Runs on this PC. No API keys.
"""
import argparse
from collections import Counter
import csv
import json
import re
import sys
import time
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote_plus

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

import niches
from audit import audit, category_scores, score, severity, sort_findings, tags
from sources import osm_leads, reg_domain, search_leads

warnings.filterwarnings("ignore")
HERE = Path(__file__).parent
CACHE = HERE / "cache"
OUT = HERE / "output"
MASTER = HERE / "leads-master.xlsx"
DATE_FMT = "%d-%b-%Y"
XL_DATE = "DD-MMM-YYYY"
TODAY = datetime.now()


def log(msg):
    print(msg, flush=True)


def slugify(s):
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", s.lower())).strip("-")


# ---------------------------------------------------------------- master tracker
MASTER_COLS = ["Business", "Website / profile", "Group", "Niche", "City", "Biggest problem", "Opening line",
               "Owner", "Email", "Phone", "Status", "Date found", "Date sent", "Follow-up due", "Notes", "Run file"]


def master_keys():
    if not MASTER.exists():
        return set()
    wb = openpyxl.load_workbook(MASTER, read_only=True)
    keys = set()
    for name in ("Leads", "Garbage"):  # Garbage = leads you rejected; never bring them back
        if name in wb.sheetnames:
            keys |= {key_of(str(r[1] or ""), str(r[0] or ""), str(r[4] or ""))
                     for r in wb[name].iter_rows(min_row=2, values_only=True) if r and (r[0] or r[1])}
    return keys


def key_of(site_or_profile, name="", city=""):
    if site_or_profile and re.match(r"https?://", site_or_profile) and not re.search(r"facebook|instagram|yelp", site_or_profile):
        return reg_domain(site_or_profile)
    if site_or_profile:
        return site_or_profile.lower().rstrip("/")
    return f"{name.lower().strip()}|{city.lower().split(',')[0].strip()}"


def master_open():
    if MASTER.exists():
        wb = openpyxl.load_workbook(MASTER)
        return wb, wb["Leads"]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Leads"
    ws.append(MASTER_COLS)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="14524E")
    for i, w in enumerate([26, 34, 14, 14, 14, 44, 60, 22, 28, 16, 11, 13, 13, 13, 30, 30], 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    ws.freeze_panes = "B2"
    dv = DataValidation(type="list", formula1='"New,Sent,Replied,Won,Dead"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add("K2:K5000")
    notes = wb.create_sheet("How to use")
    for line in [
        "One row per business, ever. Every run adds only businesses that aren't already here.",
        "Status: New -> Sent -> Replied -> Won, or Dead. Pick from the dropdown.",
        "Date sent: type the date you emailed them (e.g. 15-Oct-2026). Follow-up due fills in by itself (+4 days).",
        "Filter Status = Sent and Follow-up due <= today to see who needs a follow-up.",
        "Filter by Niche or Group after a few weeks to see what actually gets replies.",
        "Garbage sheet: leads you rejected. Move a row there to drop it; the tool never adds those businesses again.",
    ]:
        notes.append([line])
    notes.column_dimensions["A"].width = 110
    return wb, ws


def master_append(rows, niche_label, run_file):
    wb, ws = master_open()
    added = 0
    for r in rows:
        if r["group"] in ("Skip", "Chain (skipped)"):
            continue
        ws.append([r["name"], r.get("website") or r.get("profile", ""), r["group"], niche_label, r.get("city", ""),
                   r.get("biggest", ""), r.get("opening", ""), r.get("owner", ""), ", ".join(r.get("email_list", [])),
                   r.get("phone_out", ""), "New", TODAY.replace(hour=0, minute=0, second=0, microsecond=0), None, None,
                   "", run_file])
        n = ws.max_row
        ws.cell(n, 12).number_format = XL_DATE
        ws.cell(n, 13).number_format = XL_DATE
        ws.cell(n, 14).value = f'=IF(M{n}="","",M{n}+4)'
        ws.cell(n, 14).number_format = XL_DATE
        for c in ws[n]:
            c.alignment = Alignment(wrap_text=True, vertical="top")
        added += 1
    try:
        wb.save(MASTER)
    except PermissionError:
        log(f"  !! {MASTER.name} is open in Excel -- close it and run again to update the master tracker")
        return 0
    return added


def master_mark_deep(keys_to_note: dict):
    """keys_to_note: key -> short note. Paints Business + Group red = reach out first."""
    if not MASTER.exists():
        return
    wb = openpyxl.load_workbook(MASTER)
    ws = wb["Leads"]
    for row in ws.iter_rows(min_row=2):
        k = key_of(str(row[1].value or ""), str(row[0].value or ""), str(row[4].value or ""))
        if k in keys_to_note:
            for c in (row[0], row[2]):
                c.fill = PatternFill("solid", fgColor=RED)
                c.font = Font(bold=True, color="FFFFFF")
            note = keys_to_note[k]
            if note not in str(row[14].value or ""):
                row[14].value = (str(row[14].value or "") + " " + note).strip()
    try:
        wb.save(MASTER)
    except PermissionError:
        log(f"  !! {MASTER.name} is open in Excel -- close it and re-run --deep to colour it (takes a second)")
        return False
    return True


def master_update_openings(updates: dict):
    """updates: key -> opening line (after Claude's review)."""
    if not MASTER.exists():
        return
    wb = openpyxl.load_workbook(MASTER)
    ws = wb["Leads"]
    for row in ws.iter_rows(min_row=2):
        k = key_of(str(row[1].value or ""), str(row[0].value or ""), str(row[4].value or ""))
        if k in updates:
            group, opening = updates[k]
            row[2].value = group
            row[6].value = opening
            if group == "Skip":
                row[10].value = "Dead"
                row[14].value = (row[14].value or "") + " Reviewed by Claude: site is fine, not a lead."

    try:
        wb.save(MASTER)
    except PermissionError:
        log(f"  !! {MASTER.name} is open in Excel -- close it and re-run --apply-review")


# ---------------------------------------------------------------- pipeline
FRESH = False  # --recheck-master sets this: ignore the cache, re-audit with the current rules


def cached_audit(lead, max_age_days=7):
    CACHE.mkdir(exist_ok=True)
    fp = CACHE / f"{reg_domain(lead['website'])}.json"
    if not FRESH and fp.exists() and time.time() - fp.stat().st_mtime < max_age_days * 86400:
        res = json.loads(fp.read_text(encoding="utf-8"))
        if "owner" in res:  # skip caches from the old version
            res["emails"], res["phones"] = set(res["emails"]), set(res["phones"])
            res.update({k: v for k, v in lead.items() if v and not res.get(k)})
            return res
    res = audit(lead)
    fp.write_text(json.dumps({**res, "emails": sorted(res["emails"]), "phones": sorted(res["phones"])}, indent=1),
                  encoding="utf-8")
    return res


def fmt_phone(d):
    d = re.sub(r"\D", "", d or "")
    return f"({d[:3]}) {d[3:6]}-{d[6:]}" if len(d) == 10 else d


def group_of(r):
    if r.get("chain"):
        return "Chain (skipped)"
    if r["status"].startswith("geo-blocked"):
        return "Skip"
    if r["status"] != "ok":
        return "Check by hand"
    sev = {x.get("severity") or severity(x) for x in r.get("findings") or []}
    if "New business" in r["tags"] and sev & {"deal", "conv"}:
        return "New business"
    if "deal" in sev:
        return "A: Hot"
    if "conv" in sev:
        return "B: Warm"
    return "C: Low" if sev else "Skip"


def opening_line(r, niche_word):
    city = (r.get("city") or "").split(",")[0]
    f = r.get("findings") or []
    if not r.get("website"):
        where = f"on {r['platform']}" if r.get("platform") else "on the map"
        return (f"I came across {r['name']} {where} but couldn't find a website, so people searching "
                f"\"{niche_word} {city}\" on Google won't find you.")
    if r["group"] == "New business":
        lead = f"Saw that {r['name']} is fairly new{' in ' + city if city else ''}"
        return f"{lead}. {f[0]['hook']}" if f else (
            f"{lead}, and your website is still very basic, so it isn't doing much to bring in customers yet.")
    return f[0]["hook"] if f else ""


def process(leads, nosite, niche_label, niche_word, cities, a, run_label=""):
    run_name = f"{run_label + '_' if run_label else ''}{slugify(niche_label)}_{slugify('-'.join(c.split(',')[0] for c in cities) or 'list')}_{TODAY.strftime(DATE_FMT)}_{TODAY.strftime('%H%M')}"
    run_dir = OUT / run_name
    shots = run_dir / "screenshots"
    shots.mkdir(parents=True, exist_ok=True)

    log(f"\nChecking {len(leads)} websites (page code)...")
    rows = []
    pool = ThreadPoolExecutor(a.workers)
    futs = {pool.submit(cached_audit, l): l for l in leads}
    done_futs = set()
    try:
        # a site that trickles bytes can stall a worker forever; cap the whole step
        for i, fut in enumerate(as_completed(futs, timeout=max(300, 12 * len(leads))), 1):
            done_futs.add(fut)
            try:
                r = fut.result()
            except Exception as e:
                l = futs[fut]
                r = {**l, "domain": reg_domain(l["website"]), "findings": [], "emails": set(), "phones": set(),
                     "status": f"error: {type(e).__name__}"}
            rows.append(r)
            if i % 10 == 0 or i == len(leads):
                log(f"  {i}/{len(leads)} done")
    except TimeoutError:
        stuck = [futs[f] for f in futs if f not in done_futs]
        log(f"  {len(stuck)} sites didn't answer in time; skipping them")
        for l in stuck:
            rows.append({**l, "domain": reg_domain(l["website"]), "findings": [], "emails": set(), "phones": set(),
                         "status": "error: timeout"})
    pool.shutdown(wait=False, cancel_futures=True)

    for r in rows:  # quick fetch was refused (403/502/bot check): a normal browser visit often loads fine
        if r["status"] != "ok" and re.match(r"HTTP (403|429|502|503)|bot-protected", r["status"]):
            r["final_url"], r["retry_in_browser"] = r["website"], True
    live = [r for r in rows if (r["status"] == "ok" or r.get("retry_in_browser")) and not r.get("chain") and r.get("final_url")]
    if not a.no_browser and live:
        log(f"\nOpening {len(live)} sites in a real browser (phone + desktop)...")
        import threading
        done = [0]
        lock = threading.Lock()

        def worker(chunk):
            # each thread drives its own browser (Playwright's sync API is per-thread)
            try:
                from render import Browser
                br = Browser()
            except Exception as e:
                log(f"  browser not available ({type(e).__name__}) -- run: python -m playwright install chromium")
                return
            try:
                for r in chunk:
                    fs, info = br.check(r["final_url"], r["domain"], shots)
                    if r.get("retry_in_browser") and (info.get("blocked") or info.get("error")) or info.get("geo"):
                        r["status"] = ("geo-blocked: site only serves its own country" if info.get("geo")
                                       else "bot-protected -- check by hand")
                        fs = []
                    elif r.get("retry_in_browser"):
                        r["status"] = "ok (browser only)"
                        r["findings"] = [x for x in r["findings"] if x["code"] != "http_error"]
                    have = {x["code"] for x in r["findings"]}
                    r["findings"] = sorted(r["findings"] + [x for x in fs if x["code"] not in have],
                                           key=lambda x: -x["points"])
                    if r["status"].startswith("bot-protected"):
                        r["final_url"] = r["website"]
                    else:
                        r.update(info)
                    with lock:
                        done[0] += 1
                        if done[0] % 10 == 0 or done[0] == len(live):
                            log(f"  {done[0]}/{len(live)} done")
            finally:
                br.close()

        n = min(4, len(live))
        threads = [threading.Thread(target=worker, args=(live[i::n],), daemon=True) for i in range(n)]
        for t in threads:
            t.start()
        # a page that never finishes loading can hang a browser thread; cap the whole step
        deadline = time.time() + max(600, 45 * len(live))
        for t in threads:
            t.join(timeout=max(1, deadline - time.time()))
        if any(t.is_alive() for t in threads):
            log(f"  browser step hit its time limit at {done[0]}/{len(live)}; keeping page-code results for the rest")

    for r in rows:
        if r["status"] == "ok (browser only)":
            r["status"] = "ok"
        r["findings"] = sort_findings(r.get("findings") or [])
        r["score"] = score(r) if r["status"] == "ok" else 0
        r["cats"] = category_scores(r) if r["status"] == "ok" else {}
        r["tags"] = tags(r) if r["status"] == "ok" else []
        r["group"] = group_of(r)
        r["email_list"] = sorted(r.get("emails") or [])
        r["phone_out"] = fmt_phone(r.get("phone")) or ", ".join(fmt_phone(p) for p in sorted(r.get("phones") or [])[:2])
        r["biggest"] = r["findings"][0]["evidence"] if r.get("findings") else ""
        r["opening"] = opening_line(r, niche_word)

    # Drop "no website" entries that turned out to have a site (same name or phone as an audited site)
    norm = lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower()).replace("the", "")
    site_names = {norm(r.get("name")) for r in rows if r.get("name")}
    site_phones = {p[-10:] for r in rows for p in (r.get("phones") or [])}
    nosite[:] = [n for n in nosite if norm(n["name"]) not in site_names
                 and not any(norm(n["name"]) and (norm(n["name"]) in s or s in norm(n["name"])) for s in site_names if len(s) > 6)
                 and re.sub(r"\D", "", n.get("phone") or "")[-10:] not in site_phones]
    for n in nosite:
        n.update({"group": "No website", "score": 0, "findings": [], "tags": [], "email_list": [n["email"]] if n.get("email") else [],
                  "phone_out": n.get("phone", ""), "biggest": "No website", "status": "ok", "domain": ""})
        if n.get("new_hint") or (n.get("map_added_days") or 9999) <= 365:
            n["tags"].append("New business")
        n["opening"] = opening_line(n, niche_word)

    order = {"A: Hot": 0, "New business": 1, "B: Warm": 2, "C: Low": 3, "Check by hand": 4, "Skip": 5, "Chain (skipped)": 6}
    rows.sort(key=lambda r: (order.get(r["group"], 9), -r["score"]))

    # Strongest local competitor = the cleanest local site in this run (for the comparison line)
    clean = [r for r in rows if r["status"] == "ok" and r.get("local") and r.get("alive") and not r.get("chain")]
    competitor = min(clean, key=lambda r: r["score"]) if clean else None

    run = {"run_name": run_name, "niche": niche_label, "niche_word": niche_word, "cities": cities,
           "date": TODAY.strftime(DATE_FMT), "competitor": competitor and {"name": competitor["name"], "website": competitor["website"],
                                                                         "shot_desktop": competitor.get("shot_desktop", "")},
           "rows": [{**r, "emails": sorted(r.get("emails") or []), "phones": sorted(r.get("phones") or [])} for r in rows],
           "nosite": nosite}
    (run_dir / "run.json").write_text(json.dumps(run, indent=1, default=str), encoding="utf-8")

    top = [r for r in rows if r["group"] in ("A: Hot", "New business", "B: Warm")][: a.review]
    (run_dir / "review_todo.json").write_text(json.dumps({
        "instructions": "Claude: review these, then write review_results.json and run --apply-review <this folder>.",
        "competitor": run["competitor"],
        "check_by_hand": [{"domain": r["domain"], "name": r["name"], "website": r["website"], "status": r["status"]}
                          for r in rows if r["group"] == "Check by hand" and r.get("domain")],
        "leads": [{"domain": r["domain"], "name": r["name"], "website": r.get("final_url") or r["website"],
                   "group": r["group"], "score": r["score"], "shot_mobile": r.get("shot_mobile", ""),
                   "shot_desktop": r.get("shot_desktop", ""), "first_heading": r.get("first_heading", ""),
                   "findings_to_confirm": [{"code": x["code"], "evidence": x["evidence"]} for x in r["findings"]
                                           if x["code"] in ("dead_cta", "tel_hidden", "tel_malformed", "no_form", "contact_broken", "popup")],
                   "findings": [x["evidence"] for x in r["findings"][:8]], "draft_opening": r["opening"]} for r in top],
    }, indent=1), encoding="utf-8")

    xlsx = write_run_xlsx(run, run_dir)
    added = master_append([r for r in rows if r["group"] not in ("Check by hand",)] + nosite, niche_label,
                          str(xlsx.relative_to(HERE)))
    counts = {g: sum(r["group"] == g for r in rows) for g in order}
    log(f"\nDone. Hot={counts['A: Hot']}  New business={counts['New business']}  Warm={counts['B: Warm']}  "
        f"Low={counts['C: Low']}  No website={len(nosite)}  Check by hand={counts['Check by hand']}  "
        f"Skipped={counts['Skip'] + counts['Chain (skipped)']}")
    log(f"  Added {added} new leads to {MASTER.name}")
    log(f"  Run folder: {run_dir}")
    log(f"  Spreadsheet: {xlsx}")
    log(f"  For review: {run_dir / 'review_todo.json'} ({len(top)} leads)")
    return run_dir


# ---------------------------------------------------------------- spreadsheet
RED = "C00000"
FILLS = {"A: Hot": "C6EFCE", "New business": "DDEBF7", "B: Warm": "FFEB9C", "C: Low": "F2F2F2",
         "Check by hand": "FCE4D6", "No website": "E4DFEC"}


def _sheet(wb, title, head, widths):
    ws = wb.create_sheet(title)
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="14524E")
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    ws.freeze_panes = "C2"
    return ws


def _link(cell, url, text=None):
    if url:
        cell.value = text or url
        cell.hyperlink = url if re.match(r"https?://", url) else Path(url).resolve().as_uri()
        cell.font = Font(color="0563C1", underline="single")


def _finish(ws):
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    if ws.max_row > 1:
        ws.auto_filter.ref = ws.dimensions


def write_run_xlsx(run, run_dir):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    head = ["Rank", "Group", "Business", "Website", "Owner", "Email", "Phone", "City", "Score",
            "Conversion", "Design", "Branding", "Trust", "Tags", "Biggest problem", "All problems + proof",
            "Claude's critique", "Visual scores (1-5)", "Opening line", "Competitor", "Ads tracking on site",
            "Check ads", "Hiring", "Phone screenshot", "Desktop screenshot", "Date found", "Deep check", "Confirmed by Claude"]
    widths = [6, 14, 26, 30, 22, 28, 16, 14, 7, 10, 9, 9, 8, 22, 44, 70, 50, 22, 60, 24, 14, 16, 12, 14, 14, 13, 30, 14]
    order = {"A: Hot": 0, "New business": 1, "B: Warm": 2, "C: Low": 3, "Check by hand": 4, "Skip": 5, "Chain (skipped)": 6}
    rows = sorted(run["rows"], key=lambda r: (order.get(r["group"], 9), -r["score"]))
    comp = run.get("competitor") or {}

    def add(ws, r, rank):
        ads = ", ".join(x for x, on in (("Google Ads", r.get("ads_google")), ("Meta", r.get("ads_meta"))) if on) or "None found"
        vs = r.get("visual") or {}
        ws.append([rank, r["group"], r["name"], None, r.get("owner", ""), ", ".join(r.get("emails") or []),
                   r.get("phone_out", ""), r.get("city", ""), r["score"],
                   *(r.get("cats", {}).get(k, "") for k in ("conversion", "design", "branding", "trust")),
                   ", ".join(r.get("tags") or []), r.get("biggest", ""),
                   "\n".join(f"[{x['points']}] {x['evidence']}" for x in r.get("findings") or []),
                   r.get("critique", ""), ", ".join(f"{k} {v}" for k, v in vs.items()), r.get("opening", ""),
                   r.get("competitor_line", "") or (comp.get("name", "") if r["group"] in ("A: Hot", "B: Warm", "New business") and comp.get("name") != r["name"] else ""),
                   ads, None, None, None, None, datetime.strptime(run["date"], DATE_FMT)])
        n = ws.max_row
        _link(ws.cell(n, 4), r.get("final_url") or r.get("website"), r.get("website"))
        if r.get("domain"):
            _link(ws.cell(n, 22), f"https://adstransparency.google.com/?domain={r['domain']}", "Google")
        _link(ws.cell(n, 23), r.get("hiring"), "Yes" if r.get("hiring") else None)
        _link(ws.cell(n, 24), r.get("shot_mobile"), "Phone")
        _link(ws.cell(n, 25), r.get("shot_desktop"), "Desktop")
        ws.cell(n, 26).number_format = XL_DATE
        ws.cell(n, 28).value = "Yes" if r.get("confirmed") else ("Not yet" if r["group"] in ("A: Hot", "B: Warm", "New business") else "")
        if r["group"] in FILLS:
            ws.cell(n, 2).fill = PatternFill("solid", fgColor=FILLS[r["group"]])
        if r.get("deep"):  # deep-checked = reach out first
            for col in (2, 3):
                ws.cell(n, col).fill = PatternFill("solid", fgColor=RED)
                ws.cell(n, col).font = Font(bold=True, color="FFFFFF")
            ws.cell(n, 27).value = (f"REACH OUT FIRST - {len(r.get('deep_pages') or [])} pages checked, "
                                    f"{sum(1 for x in r['findings'] if x['code'].startswith('deep_'))} extra problems")

    top = _sheet(wb, "Top leads", head, widths)
    rank = 0
    for r in rows:
        if r["group"] in ("A: Hot", "B: Warm"):
            rank += 1
            add(top, r, rank)
    _finish(top)

    new = _sheet(wb, "New businesses", head, widths)
    for i, r in enumerate([r for r in rows if r["group"] == "New business"], 1):
        add(new, r, i)
    for n in run["nosite"]:
        if "New business" in n.get("tags", []):
            new.append(["", "New business", n["name"], "", "", n.get("email", ""), n.get("phone_out", ""), n.get("city", ""),
                        "", "", "", "", "", "New business, no website", "No website yet", "", "", "", n.get("opening", "")])
            _link(new.cell(new.max_row, 4), n.get("profile"), n.get("platform") or n.get("profile"))
    _finish(new)

    ns = _sheet(wb, "No website", ["#", "Business", "Found on", "Profile", "Phone", "Email", "Address", "City",
                                   "Tags", "Opening line", "Check ads", "Date found"],
                [5, 30, 14, 40, 16, 26, 26, 14, 18, 70, 12, 13])
    for i, n in enumerate(run["nosite"], 1):
        ns.append([i, n["name"], n.get("platform") or n.get("source", ""), None, n.get("phone", ""), n.get("email", ""),
                   n.get("address", ""), n.get("city", ""), ", ".join(n.get("tags", [])), n.get("opening", ""), None,
                   datetime.strptime(run["date"], DATE_FMT)])
        _link(ns.cell(ns.max_row, 4), n.get("profile"))
        _link(ns.cell(ns.max_row, 11), "https://www.facebook.com/ads/library/?active_status=active&ad_type=all&country=ALL&q="
              + quote_plus(n["name"]), "Meta ads")
        ns.cell(ns.max_row, 12).number_format = XL_DATE
    _finish(ns)

    allws = _sheet(wb, "All checked", head + ["Site status"], widths + [30])
    for i, r in enumerate(rows, 1):
        add(allws, r, i)
        allws.cell(allws.max_row, len(head) + 1).value = r["status"]
    _finish(allws)

    howto = wb.create_sheet("How to use")
    for line in [
        f"{run['niche']} in {', '.join(run['cities']) or '(your list)'}, run on {run['date']}",
        "",
        "GROUPS",
        "A: Hot (70+): several serious, provable problems. Personal email + screenshot or short Loom. Worth a mock-up.",
        "New business: opened recently. Pitch a launch package: brand + website + Google profile + ads.",
        "B: Warm (40-69): one sharp problem. Short email that opens with it.",
        "C: Low (20-39): minor issues. Only if the niche is thin.  No website: call or message them on Facebook/Instagram.",
        "Check by hand: the site blocks automated visits. Open it yourself.",
        "",
        "SCORES: Conversion = does the site turn visitors into customers. Design = outdated / broken on phones.",
        "Branding = logo, fonts, consistency. Trust = security warnings, odd email domains, placeholder pages.",
        "Tags: 'Ad-ready' = no ad tracking found on the site (pitch ads + landing page). 'Not based in X' = adjust the pitch.",
        "",
        "BEFORE YOU SEND: open the site and click the exact button or link you quote. Rows Claude reviewed are already confirmed.",
        "Every new business here was also added to leads-master.xlsx. Track Status / Date sent there.",
    ]:
        howto.append([line])
    howto.column_dimensions["A"].width = 120

    deep_rows = [r for r in rows if r.get("deep")]
    if deep_rows:
        ds = _sheet(wb, "Deep check", ["Business", "Page", "Status", "Problems on this page", "Full-page screenshot"],
                    [28, 50, 8, 70, 14])
        for r in deep_rows:
            ds.append([r["name"], "SITE-WIDE", "", "\n".join(f"[{x['points']}] {x['evidence']}" for x in r["findings"]
                                                          if x["code"].startswith("deep_"))])
            ds.cell(ds.max_row, 1).fill = PatternFill("solid", fgColor=RED)
            ds.cell(ds.max_row, 1).font = Font(bold=True, color="FFFFFF")
            for p in r.get("deep_pages") or []:
                ds.append([r["name"], None, p.get("status") or p.get("error", ""), "\n".join(p.get("issues") or []) or "OK"])
                _link(ds.cell(ds.max_row, 2), p["url"])
                _link(ds.cell(ds.max_row, 5), p.get("shot"), "Screenshot")
        _finish(ds)
        wb.move_sheet("Deep check", offset=-(len(wb.sheetnames) - 2))

    xlsx = run_dir / f"leads_{run['run_name']}.xlsx"
    wb.save(xlsx)

    with open(run_dir / f"contacts_{run['run_name']}.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["email", "first_name", "company_name", "website", "city", "phone", "group", "personalization"])
        for r in rows:
            if r.get("emails") and r["group"] in ("A: Hot", "B: Warm", "New business") and r.get("opening"):
                owner = (r.get("owner") or "").replace("Dr. ", "Dr ").split(" (")[0]
                first = owner.split()[0] if owner and not owner.startswith("Dr") else owner
                w.writerow([r["emails"][0], first, r["name"], r["website"], r.get("city", ""), r.get("phone_out", ""),
                            r["group"], r["opening"]])
    return xlsx


# ---------------------------------------------------------------- apply Claude's review
def apply_review(run_dir: Path):
    run_dir = run_dir.resolve()
    run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    res_fp = run_dir / "review_results.json"
    if not res_fp.exists():
        sys.exit(f"No review_results.json in {run_dir}")
    reviews = {x["domain"]: x for x in json.loads(res_fp.read_text(encoding="utf-8"))}
    updates, rescued = {}, []
    for r in run["rows"]:
        rv = reviews.get(r["domain"])
        if not rv:
            continue
        drop = set(rv.get("false_positives") or [])
        r["findings"] = [x for x in r["findings"] if x["code"] not in drop and x["evidence"] not in drop]
        r["critique"] = rv.get("critique", "")
        r["visual"] = rv.get("visual") or {}
        r["opening"] = rv.get("opening_line") or r["opening"]
        r["competitor_line"] = rv.get("competitor", "")
        r["biggest"] = r["findings"][0]["evidence"] if r["findings"] else r["biggest"]
        for x in rv.get("confirmed_dealbreakers") or []:  # deal-breakers Claude confirmed by hand in a real browser
            if not any(f["evidence"] == x for f in r["findings"]):
                r["findings"].insert(0, {"points": 40, "code": "confirmed_dealbreaker", "evidence": x, "hook": x})
        for x in rv.get("added_findings") or []:  # problems Claude saw on a site the tool couldn't open
            if any(f["evidence"] == x for f in r["findings"]):
                continue
            r["findings"].insert(0, {"points": 20, "code": "seen_by_claude", "evidence": x, "hook": x})
        r["findings"] = sort_findings(r["findings"])
        r["biggest"] = r["findings"][0]["evidence"] if r["findings"] else r.get("biggest", "")
        if not rv.get("group") and r["status"] == "ok":
            r["group"] = group_of(r)
        r["confirmed"] = (rv.get("group") or r["group"]) not in ("Skip", "C: Low")
        if rv.get("group"):
            if r["group"] == "Check by hand" and rv["group"] not in ("Skip", "Check by hand"):
                r["status"] = "ok (opened by Claude)"
                rescued.append(r)
            r["group"] = rv["group"]
        r["biggest"] = r["findings"][0]["evidence"] if r["findings"] else r.get("biggest", "")
        if r["group"] == "Skip":
            r["opening"] = ""
        updates[key_of(r["website"])] = (r["group"], r["opening"])
    (run_dir / "run.json").write_text(json.dumps(run, indent=1, default=str), encoding="utf-8")
    xlsx = write_run_xlsx(run, run_dir)
    master_update_openings(updates)
    if rescued:
        master_append(rescued, run["niche"], str((run_dir / f"leads_{run['run_name']}.xlsx").relative_to(HERE)))
        log(f"Added {len(rescued)} sites that only Claude could open to the master tracker")
    log(f"Applied {len(updates)} reviews -> {xlsx}")


# ---------------------------------------------------------------- deep check
def run_deep(run_dir: Path, groups: list, max_pages=20):
    from deep import deep_check
    from render import Browser
    from audit import category_scores
    run_dir = run_dir.resolve()
    run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    targets = [r for r in run["rows"] if r["group"] in groups and r.get("final_url") or
               (r["group"] in groups and r.get("website"))]
    if not targets:
        log(f"No leads in {groups} to deep-check.")
        return
    log(f"Deep-checking {len(targets)} lead(s): up to {max_pages} pages each on a phone-sized browser...")
    br = Browser()
    notes = {}
    try:
        for r in targets:
            if r.get("deep"):  # already crawled -- just re-mark
                notes[key_of(r["website"])] = (f"REACH OUT FIRST (deep-checked {run['date']}: {len(r['deep_pages'])} pages, "
                                               f"{sum(1 for x in r['findings'] if x['code'].startswith('deep_'))} extra problems)")
                continue
            t0 = time.time()
            fs, pages = deep_check(br, r.get("final_url") or r["website"], r["domain"],
                                   run_dir / "deep" / r["domain"], max_pages)
            have = {(x["code"], x["evidence"]) for x in r["findings"]}
            r["findings"] = sorted(r["findings"] + [x for x in fs if (x["code"], x["evidence"]) not in have],
                                   key=lambda x: -x["points"])
            r["findings"] = sort_findings(r["findings"])
            r["deep"], r["deep_pages"] = True, pages
            r["cats"] = category_scores(r)
            notes[key_of(r["website"])] = f"REACH OUT FIRST (deep-checked {run['date']}: {len(pages)} pages, {len(fs)} extra problems)"
            log(f"  {r['name']}: {len(pages)} pages, {len(fs)} extra problems ({time.time() - t0:.0f}s)")
    finally:
        br.close()
    (run_dir / "run.json").write_text(json.dumps(run, indent=1, default=str), encoding="utf-8")
    xlsx = write_run_xlsx(run, run_dir)
    ok = master_mark_deep(notes)
    log(f"Done. Marked red in {xlsx.name}" + (f" and {MASTER.name}" if ok else "") + ". See the 'Deep check' tab for every page.")


# ---------------------------------------------------------------- re-check the master tracker
def recheck_master(a):
    """Re-audit every lead in the master tracker with the current rules. Keeps Hot / Warm / New business /
    No website, removes the rest, and keeps your Status / Date sent / Notes. The old file is backed up."""
    global FRESH
    if not MASTER.exists():
        sys.exit("No master tracker yet.")
    try:
        open(MASTER, "r+b").close()
    except PermissionError:
        sys.exit(f"{MASTER.name} is open in Excel -- close it first.")
    ws = openpyxl.load_workbook(MASTER)["Leads"]
    old = [dict(zip(MASTER_COLS, [c.value for c in row])) for row in ws.iter_rows(min_row=2) if row[0].value or row[1].value]
    keep_user = {key_of(str(o["Website / profile"] or ""), str(o["Business"] or ""), str(o["City"] or "")):
                 (o["Status"], o["Date sent"], o["Notes"]) for o in old}
    # earlier reviews and no-website records; newest run last so it wins
    reviews, nosite_prev = {}, {}
    for rd in sorted(OUT.glob("*/run.json"), key=lambda p: p.stat().st_mtime):
        rr = rd.parent / "review_results.json"
        if rr.exists():
            for x in json.loads(rr.read_text(encoding="utf-8")):
                reviews[x["domain"]] = x
        for n in json.loads(rd.read_text(encoding="utf-8")).get("nosite", []):
            nosite_prev[key_of(n.get("profile", ""), n["name"], n.get("city", ""))] = n
    backup = MASTER.with_name(f"leads-master_backup_{TODAY.strftime(DATE_FMT)}_{TODAY.strftime('%H%M')}.xlsx")
    MASTER.rename(backup)
    garbage_src = backup  # the Garbage sheet is copied back into the rebuilt tracker below
    log(f"Backed up the old tracker to {backup.name}")

    sites, nosite = [], []
    for o in old:
        url = str(o["Website / profile"] or "")
        if url and not re.search(r"facebook|instagram|yelp", url):
            sites.append({"name": o["Business"] or "", "website": url, "city": o["City"] or "", "phone": "",
                          "email": (o["Email"] or "").split(",")[0].strip(), "source": "re-check"})
        else:
            k = key_of(url, str(o["Business"] or ""), str(o["City"] or ""))
            nosite.append(nosite_prev.get(k) or {"name": o["Business"], "website": "", "profile": url, "platform": "",
                                                 "phone": o["Phone"] or "", "email": o["Email"] or "", "city": o["City"] or ""})
    niche_label = Counter(o["Niche"] for o in old).most_common(1)[0][0]
    n = next((v for v in niches.NICHES.values() if v["label"] == niche_label), {"queries": ["business"]})
    FRESH = True
    cities = sorted({x["city"] for x in sites if x["city"]})
    run_dir = process(sites, nosite, niche_label, n["queries"][0], cities, a, run_label="recheck")
    # carry earlier review decisions over to the re-checked run
    run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    # keep Claude's "not a real lead" calls (Skip); every other group is decided fresh by the current rules
    carried = [{**reviews[r["domain"]], "group": "Skip" if reviews[r["domain"]].get("group") == "Skip" else ""}
               for r in run["rows"] if r.get("domain") in reviews]
    if carried:
        (run_dir / "review_results.json").write_text(json.dumps(carried, indent=1), encoding="utf-8")
        apply_review(run_dir)
        run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    # rebuild the master: good leads only, your columns restored
    MASTER.unlink(missing_ok=True)
    good = [r for r in run["rows"] if r["group"] in ("A: Hot", "B: Warm", "New business")]
    removed = [r for r in run["rows"] if r not in good]
    master_append(good + run["nosite"], niche_label, str((run_dir / f"leads_{run['run_name']}.xlsx").relative_to(HERE)))
    wb = openpyxl.load_workbook(MASTER)
    ws = wb["Leads"]
    for row in ws.iter_rows(min_row=2):
        k = key_of(str(row[1].value or ""), str(row[0].value or ""), str(row[4].value or ""))
        if k in keep_user:
            st, sent, notes = keep_user[k]
            row[10].value = st or "New"
            if sent:
                row[12].value = sent
            if notes:
                row[14].value = notes
    src = openpyxl.load_workbook(garbage_src)
    if "Garbage" in src.sheetnames:
        import copy
        g_old, g = src["Garbage"], wb.create_sheet("Garbage", 1)
        for row in g_old.iter_rows():
            for c in row:
                n = g.cell(c.row, c.column, c.value)
                n._style = copy.copy(c._style)
        for k, d in g_old.column_dimensions.items():
            g.column_dimensions[k].width = d.width
        g.freeze_panes = "B2"
    wb.save(MASTER)
    log(f"Kept {len(good)} websites + {len(run['nosite'])} no-website leads. Removed {len(removed)}:")
    for r in removed:
        why = r["status"] if r["status"] != "ok" else ("cosmetic problems only" if r["group"] == "C: Low" else
                                                        "no real problems" if r["group"] == "Skip" else r["group"])
        log(f"  - {r['name'] or r['domain']}: {why}")
    return run_dir


# ---------------------------------------------------------------- CLI
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("niche", nargs="?", help='type of business, e.g. dentist, "law firm", msp (see --list-niches)')
    ap.add_argument("cities", nargs="*", help='one or more cities, e.g. "Boise, ID" Dubai')
    ap.add_argument("--urls", help="text file with one website per line (skips searching)")
    ap.add_argument("--limit", type=int, default=60, help="max websites to check (default 60)")
    ap.add_argument("--review", type=int, default=10, help="how many top leads to hand to Claude (default 10)")
    ap.add_argument("--no-browser", action="store_true", help="skip the real-browser checks (faster, fewer findings)")
    ap.add_argument("--no-search", action="store_true", help="map data only, skip DuckDuckGo")
    ap.add_argument("--include-known", action="store_true", help="don't skip businesses already in leads-master.xlsx")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--list-niches", action="store_true")
    ap.add_argument("--apply-review", metavar="RUN_FOLDER")
    ap.add_argument("--recheck-master", action="store_true", help="re-check every lead in leads-master.xlsx, keep only good ones")
    ap.add_argument("--deep", metavar="RUN_FOLDER", help="deep-check the best leads of a finished run (marks them red)")
    ap.add_argument("--deep-groups", default="A: Hot", help='groups to deep-check, comma-separated (default "A: Hot")')
    ap.add_argument("--deep-pages", type=int, default=20)
    a = ap.parse_args()

    if a.list_niches:
        for k, v in niches.NICHES.items():
            print(f"  {k:<14} {v['label']}")
        print('\nAnything else works as free text, e.g. "wedding photographer"')
        return
    if a.apply_review:
        return apply_review(Path(a.apply_review))
    if a.recheck_master:
        return recheck_master(a)
    if a.deep:
        return run_deep(Path(a.deep), [g.strip() for g in a.deep_groups.split(",")], a.deep_pages)
    if not a.urls and not (a.niche and a.cities):
        ap.error('give a type of business and at least one city, e.g.  dentist "Boise, ID"   (or --urls file.txt)')

    sites, nosite = [], []
    if a.urls:
        label, word = Path(a.urls).stem, "business"
        for line in Path(a.urls).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                sites.append({"name": "", "website": line if line.startswith("http") else "https://" + line,
                              "phone": "", "email": "", "city": "", "source": "your list"})
    else:
        n = niches.resolve(a.niche)
        label, word = n["label"], n["queries"][0]
        for city in a.cities:
            log(f"\n== {label} in {city}")
            s1, n1 = osm_leads(city, n["osm"], log, n.get("name_filter"))
            sites += s1
            nosite += n1
            if not a.no_search:
                s2, n2 = search_leads(city, n["queries"], log=log)
                sites += s2
                nosite += n2

    known = set() if a.include_known else master_keys()
    uniq, seen_ns = {}, set()
    for l in sites:
        d = reg_domain(l["website"])
        if d in known:
            continue
        if d not in uniq or (not uniq[d]["name"] and l["name"]) or l.get("new_hint"):
            uniq[d] = {**uniq.get(d, {}), **{k: v for k, v in l.items() if v}} if d in uniq else l
    site_keys = {key_of(l["website"]) for l in uniq.values()}
    names_with_site = {re.sub(r"[^a-z0-9]", "", (l.get("name") or "").lower()) for l in uniq.values()}
    ns_out = []
    for n_ in nosite:
        k = key_of(n_.get("profile", ""), n_["name"], n_.get("city", ""))
        nm = re.sub(r"[^a-z0-9]", "", n_["name"].lower())
        if k in known or k in seen_ns or k in site_keys or (nm and nm in names_with_site) or not n_["name"]:
            continue
        seen_ns.add(k)
        ns_out.append(n_)
    leads = list(uniq.values())[: a.limit]
    log(f"\nFound {len(leads)} websites + {len(ns_out)} businesses without one "
        f"({len(known)} already in your master tracker were skipped)")
    if not leads and not ns_out:
        log("Nothing new to check. Try another city or niche.")
        return
    process(leads, ns_out, label, word, a.cities, a)


if __name__ == "__main__":
    sys.exit(main())
