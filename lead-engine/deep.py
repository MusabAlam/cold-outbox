"""Deep check: crawls up to 20 pages of one site on a phone-sized browser and finds problems the quick
check can't see -- broken pages and links, broken images, buttons that lead nowhere, placeholder text,
inconsistent contact details, thin or stale pages. Never submits forms or types anything."""
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests

from audit import F
from sources import UA, reg_domain

PRIORITY = re.compile(r"book|schedul|appoint|consult|contact|pricing|price|special|offer|service|treatment|"
                      r"about|team|staff|provider|gallery|before|review|testimon|blog|news|faq|membership|shop", re.I)
SKIP_EXT = re.compile(r"\.(pdf|jpe?g|png|gif|webp|svg|zip|mp4|mov|docx?|xlsx?)(\?|$)", re.I)
CTA = re.compile(r"(book|schedule|appointment|consult|contact|get started|request|reserve|call|quote)", re.I)
SOCIAL = re.compile(r"facebook|instagram|linkedin|twitter|x\.com|tiktok|youtube|pinterest|yelp|google\.|goo\.gl|maps\.app", re.I)
PLACEHOLDER = re.compile(r"lorem ipsum|dolor sit amet|sample page|hello world!|your (title|text|content) here|"
                         r"insert (text|image)|under construction|page not found|error:|"
                         r"filler@|example@|yourname@|\[(business|company) name\]|add your|click here to edit", re.I)
DATE_RE = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? \d{1,2},? (20\d{2})\b")
MONTHS = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}

PAGE_JS = r"""
() => {
  const vw = innerWidth;
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const body = document.body ? document.body.innerText : '';
  const brokenImgs = [...document.images].filter(i => i.complete && i.naturalWidth === 0 && vis(i) &&
      !/data:|pixel|track|spacer/i.test(i.currentSrc || i.src)).map(i => (i.currentSrc || i.src).slice(0, 140));
  const links = [...document.querySelectorAll('a[href]')].map(a => ({href: a.href, text: (a.innerText || a.getAttribute('aria-label') || '').trim().slice(0, 60)}));
  const desc = document.querySelector('meta[name="description"]');
  return { title: document.title, words: body.split(/\s+/).filter(Boolean).length, body: body.slice(0, 20000),
           brokenImgs, links, hscroll: document.documentElement.scrollWidth > vw + 8,
           pageWidth: document.documentElement.scrollWidth, vw,
           hasForm: !!document.querySelector('form input, form textarea, iframe[src*="form"], iframe[src*="book"]'),
           metaDesc: desc ? (desc.content || '').trim() : '' };
}
"""


def _digits(s):
    d = re.sub(r"\D", "", s)
    return d[1:] if len(d) == 11 and d.startswith("1") else d


def _status(url, session):
    try:
        r = session.head(url, timeout=12, allow_redirects=True)
        if r.status_code in (403, 405, 501) or r.status_code >= 500:
            r = session.get(url, timeout=15, allow_redirects=True, stream=True)
        return r.status_code
    except requests.RequestException:
        return None


def deep_check(browser, site_url: str, domain: str, out_dir: Path, max_pages=20, log=print):
    """browser = render.Browser. Returns (findings, pages) where pages = [{url, title, shot, issues}]."""
    out_dir.mkdir(parents=True, exist_ok=True)
    ctx = browser.mobile
    findings, pages = [], []
    session = requests.Session()
    session.headers["User-Agent"] = UA

    def visit(url, idx):
        page = ctx.new_page()
        page.set_default_timeout(15000)
        info = {"url": url, "status": None, "issues": [], "shot": ""}
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=20000)
            info["status"] = resp.status if resp else None
            try:
                page.wait_for_load_state("load", timeout=6000)
            except Exception:
                pass
            page.evaluate("""async () => { for (let y = 0; y < document.body.scrollHeight && y < 30000; y += innerHeight * 0.8) {
                window.scrollTo(0, y); await new Promise(r => setTimeout(r, 120)); } window.scrollTo(0, 0); }""")
            page.wait_for_timeout(1200)
            data = page.evaluate(PAGE_JS)
            fp = out_dir / f"{idx:02d}_{re.sub(r'[^a-z0-9]+', '-', urlparse(url).path.lower()).strip('-') or 'home'}.jpg"
            page.screenshot(path=str(fp), full_page=True, type="jpeg", quality=45)
            info["shot"] = str(fp)
            info.update(data)
        except Exception as e:
            info["error"] = type(e).__name__
        finally:
            page.close()
        return info

    home = visit(site_url, 0)
    if home.get("error") or not home.get("links"):
        return [], [home]
    pages.append(home)

    # pick pages: same site, html, high-intent first
    seen, cands = {site_url.rstrip("/")}, []
    for l in home["links"]:
        u = l["href"].split("#")[0].rstrip("/")
        if not u.startswith("http") or reg_domain(u) != domain or SKIP_EXT.search(u) or u in seen:
            continue
        seen.add(u)
        cands.append((0 if PRIORITY.search(u + " " + l["text"]) else 1, len(urlparse(u).path), u))
    for _, _, u in sorted(cands)[: max_pages - 1]:
        pages.append(visit(u, len(pages)))

    # ---------------- per-page problems
    phones, emails, years, titles = Counter(), Counter(), Counter(), Counter()
    link_sources = defaultdict(set)
    blog_dates = []
    for p in pages:
        path = urlparse(p["url"]).path or "/"
        if p.get("error"):
            continue
        if p["status"] and p["status"] >= 400:
            findings.append(F(30, "deep_broken_page", f"{path} returns HTTP {p['status']}",
                              f"The {path} page on {domain}, which is linked from your homepage, shows an error ({p['status']})."))
            p["issues"].append(f"Page returns error {p['status']}")
            continue
        body = p.get("body", "")
        m = PLACEHOLDER.search(body)
        if m:
            i = m.start()
            snip = body[max(0, i - 40): i + 60].replace("\n", " ").strip()
            findings.append(F(25, "deep_placeholder", f'{path}: "...{snip}..."',
                              f'The {path} page on {domain} still has unfinished text ("{m.group(0)}").'))
            p["issues"].append(f'Unfinished text: "{m.group(0)}"')
        if p.get("brokenImgs"):
            findings.append(F(15, "deep_broken_img", f"{path}: {len(p['brokenImgs'])} broken image(s), e.g. {p['brokenImgs'][0]}",
                              f"The {path} page on {domain} has {len(p['brokenImgs'])} image(s) that don't load."))
            p["issues"].append(f"{len(p['brokenImgs'])} broken image(s)")
        if p.get("hscroll"):
            findings.append(F(15, "deep_h_scroll", f"{path}: {p['pageWidth']}px wide on a {p['vw']}px phone",
                              f"On a phone, the {path} page on {domain} scrolls sideways."))
            p["issues"].append("Scrolls sideways on a phone")
        if path != "/" and p.get("words", 999) < 80:
            findings.append(F(8, "deep_thin_page", f"{path}: only {p.get('words')} words",
                              f"The {path} page on {domain} is nearly empty ({p.get('words')} words)."))
            p["issues"].append(f"Nearly empty ({p.get('words')} words)")
        if not p.get("metaDesc"):
            p["issues"].append("No Google description (meta description)")
        if re.search(r"contact|book|appoint|schedul", path, re.I) and not p.get("hasForm") and "@" not in body:
            findings.append(F(15, "deep_no_form", f"{path}: no form, booking widget or email",
                              f"The {path} page on {domain} has no form, booking tool or email; only a phone number."))
            p["issues"].append("No form or booking tool")
        for n in re.findall(r"\(?\b\d{3}\)?[\s.\-]\d{3}[\s.\-]\d{4}\b", body):
            phones[_digits(n)] += 1
        for e in re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}", body):
            emails[e.lower()] += 1
        for y in re.findall(r"(?:©|copyright)\s*(?:\D{0,20})((?:19|20)\d{2})", body, re.I):
            years[y] += 1
        titles[p.get("title", "").strip()] += 1
        for l in p.get("links", []):
            u = l["href"].split("#")[0]
            if u.startswith("http") and not SKIP_EXT.search(u):
                link_sources[u].add((path, l["text"]))
        if re.search(r"blog|news|article|post", path, re.I):
            blog_dates += [(int(y), MONTHS[mo[:3]]) for mo, y in DATE_RE.findall(body)]

    # ---------------- links that go nowhere (booking/contact buttons first, then other internal links)
    crawled = {p["url"].rstrip("/") for p in pages}
    to_check = sorted(link_sources, key=lambda u: (0 if any(CTA.search(t) for _, t in link_sources[u]) else 1,
                                                   0 if reg_domain(u) == domain else 1))
    checked = 0
    for u in to_check:
        if checked >= 60:
            break
        if SOCIAL.search(u) or u.rstrip("/") in crawled or (reg_domain(u) != domain and not any(CTA.search(t) for _, t in link_sources[u])):
            continue
        checked += 1
        st = _status(u, session)
        if st and st >= 400 and st not in (403, 429):
            src_path, text = sorted(link_sources[u])[0]
            is_cta = CTA.search(text or "") or re.search(r"book|appoint|schedul", u, re.I)
            if not text and is_cta:
                text = "online booking"
            findings.append(F(30 if is_cta else 12, "deep_broken_link",
                              f'{src_path}: "{text or u}" -> {u} returns {st}',
                              f'The "{text or "link"}" link on the {src_path} page of {domain} leads to an error page ({st}).'
                              if text else f"A link on the {src_path} page of {domain} leads to an error page ({st})."))

    # ---------------- cross-page consistency
    main_phones = [p for p, c in phones.most_common() if len(p) == 10]
    if len(main_phones) >= 3:
        nice = ", ".join(f"({p[:3]}) {p[3:6]}-{p[6:]}" for p in main_phones[:4])
        findings.append(F(12, "deep_many_phones", f"{len(main_phones)} different phone numbers across pages: {nice}",
                          f"{domain} lists {len(main_phones)} different phone numbers across its pages, so it's unclear which one to call."))
    biz_emails = [e for e in emails if not re.search(r"example|sentry|wix|domain\.com", e)]
    if len(biz_emails) >= 3:
        findings.append(F(8, "deep_many_emails", f"{len(biz_emails)} different email addresses: {', '.join(biz_emails[:4])}",
                          f"{domain} shows {len(biz_emails)} different email addresses across its pages."))
    if len(years) >= 2:
        findings.append(F(8, "deep_mixed_years", f"different © years across pages: {', '.join(sorted(years))}",
                          f"Different pages on {domain} show different copyright years ({', '.join(sorted(years))})."))
    dup = [t for t, c in titles.items() if t and c >= 3]
    if dup:
        findings.append(F(8, "deep_dup_titles", f'{titles[dup[0]]} pages share the title "{dup[0][:60]}"',
                          f'{titles[dup[0]]} pages on {domain} have the same title in Google ("{dup[0][:50]}"), so they compete with each other.'))
    no_desc = sum(1 for p in pages if not p.get("error") and not p.get("metaDesc"))
    if no_desc >= max(3, len(pages) // 2):
        findings.append(F(8, "deep_no_meta", f"{no_desc} of {len(pages)} pages have no meta description",
                          f"{no_desc} of the {len(pages)} pages I checked on {domain} have no description for Google search results."))
    if blog_dates:
        y, m = max(blog_dates)
        months_old = (datetime.now().year - y) * 12 + datetime.now().month - m
        if months_old >= 12:
            findings.append(F(10, "deep_stale_blog", f"newest blog post dated {m}/{y} ({months_old} months ago)",
                              f"The newest post on the {domain} blog is from {datetime(y, m, 1):%B %Y}."))
    slim = [{"url": p["url"], "title": p.get("title", ""), "status": p.get("status"), "shot": p.get("shot", ""),
             "issues": p.get("issues", []), "error": p.get("error", "")} for p in pages]
    return findings, slim
