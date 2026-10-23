"""Site audit: fetch homepage + contact page, find quotable defects, score the lead.

Every finding carries evidence (the exact text/href seen) and a draft opening line.
Findings are from fetched HTML only -- JavaScript-driven buttons can be false positives,
so always click the thing yourself before quoting it in an email.
"""
import re
import time
from datetime import date
from urllib.parse import urljoin, urlparse
from urllib import robotparser

import requests
from bs4 import BeautifulSoup

from sources import UA, reg_domain, domain_age_days

YEAR = date.today().year
JUNK_MAIL = re.compile(r"^(you|your|name|email|user|test|someone|john\.?doe|jane)@|abc\.com|devtest|yourbusiness|yourdomain|yoursite|example|sentry|wixpress|domain\.com|schema|w3\.org")
FREE_MAIL = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "aol.com", "icloud.com", "live.com", "msn.com"}
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
CTA_RE = re.compile(r"\b(book|schedule|quote|pricing|price|contact|call (us|now|today)|get started|consult|assessment|audit|"
                    r"estimate|talk|demo|sign up|apply|buy|order|request|enquir|inquir|free)\b", re.I)
JS_HINT = re.compile(r"modal|popup|popmake|toggle|dropdown|menu|calendly|hs-cta|lightbox|elementor|accordion|tab", re.I)
COPY_RE = re.compile(r"(?:©|&copy;|\bcopyright\b|\(c\))\s*[^0-9©]{0,40}?((?:19|20)\d{2})(?:\s*[-–—]\s*((?:19|20)\d{2}))?", re.I)
PLACEHOLDER = [
    (r"lorem ipsum", "lorem ipsum"), (r"just another wordpress site", "Just another WordPress site"),
    (r"\bsample page\b", "Sample Page"), (r"hello world!", "Hello world!"),
    (r"form not found", "Contact form not found"),
    (r"your (text|title|content) here", None), (r"\binsert (text|image|content)\b", None),
    (r"[a-z] ?\.{5,}", None),
]
OUTDATED = [
    (r"\bG Suite\b", "G Suite", "Google renamed it Workspace in 2020"),
    (r"(?<!Microsoft )\bOffice 365\b", "Office 365", "Microsoft renamed it Microsoft 365 in 2020"),
    (r"\b(Silver|Gold) (Certified )?Partner\b", "Microsoft Silver/Gold Partner", "Microsoft retired those tiers in 2022"),
    (r"\bSymantec\b", "Symantec", "the brand was retired in 2019"),
    (r"\bWindows 7\b", "Windows 7", "it has been unsupported since 2020"),
    (r"\bInternet Explorer\b", "Internet Explorer", "it was retired in 2022"),
    (r"\bAdobe Flash\b", "Adobe Flash", "it was discontinued in 2020"),
    (r"plus\.google\.com|\bGoogle\+", "Google+", "it shut down in 2019"),
    (r"\bCOVID-19 (update|notice|response)\b", "a COVID-19 notice", "it reads as a page nobody has touched since 2020"),
]
FORM_HINT = re.compile(r"wpcf7|gform|wpforms|hsforms|hbspt\.forms|jotform|typeform|formstack|cognitoforms|"
                       r"calendly|acuityscheduling|tally\.so|formspree|netlify|ninja-forms|fluentform|elementor-form", re.I)
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})


PARKED = re.compile(r"default server vhost|domain name is either not yet pointed|this domain (is|may be) for sale|"
                    r"parked free|welcome to nginx|apache2? .{0,20}default page|index of /|account suspended|"
                    r"website coming soon|site is under construction", re.I)
KEY_PAGES = re.compile(r"pricing|price|plans|quote|book|schedule|consult|assessment|managed|services?/?$|about", re.I)


def fetch(url):
    t0 = time.time()
    try:
        try:
            r = SESSION.get(url, timeout=20, allow_redirects=True)
        except (requests.exceptions.ConnectTimeout, requests.exceptions.ReadTimeout):
            r = SESSION.get(url, timeout=40, allow_redirects=True)
        ssl_ok = True
        if "charset" not in r.headers.get("content-type", "").lower():
            r.encoding = r.apparent_encoding
    except requests.exceptions.SSLError:
        r = SESSION.get(url, timeout=20, allow_redirects=True, verify=False)
        ssl_ok = False
    return r, time.time() - t0, ssl_ok


def allowed(url):
    rp = robotparser.RobotFileParser()
    p = urlparse(url)
    try:
        r = SESSION.get(f"{p.scheme}://{p.netloc}/robots.txt", timeout=10)
        if r.status_code >= 400:
            return True
        rp.parse(r.text.splitlines())
        return rp.can_fetch(UA, url)
    except requests.RequestException:
        return True


def visible_text(soup):
    s = BeautifulSoup(str(soup), "html.parser")
    for t in s(["script", "style", "noscript", "template"]):
        t.decompose()
    return re.sub(r"\s+", " ", s.get_text(" "))


def digits(s):
    d = re.sub(r"\D", "", s)
    return d[1:] if len(d) == 11 and d.startswith("1") else d


def F(points, code, evidence, hook):
    return {"points": points, "code": code, "evidence": evidence, "hook": hook}


def audit_page(url, soup, html, text, domain, where):
    out = []
    # 1. Dead CTAs
    seen = set()
    for a in soup.find_all("a"):
        label = a.get_text(" ", strip=True)
        href = (a.get("href") or "").strip()
        if not label or len(label) > 60 or not CTA_RE.search(label):
            continue
        if href not in ("", "#", "#!", "javascript:void(0)", "javascript:void(0);", "javascript:;"):
            continue
        attrs = " ".join(f"{k}={v}" for k, v in a.attrs.items())
        parent_cls = " ".join(a.parent.get("class", [])) if a.parent else ""
        if any(k.startswith(("on", "data-", "aria-controls", "aria-haspopup")) for k in a.attrs) \
                or JS_HINT.search(attrs) or JS_HINT.search(parent_cls) or "has-children" in parent_cls:
            continue
        if label.lower() in seen:
            continue
        seen.add(label.lower())
        out.append(F(30, "dead_cta", f'{where}: "{label}" -> href="{href}"',
                     f'The "{label}" button on {domain} doesn\'t go anywhere (it links to "{href or "nothing"}").'))
    # 2. Phone links that dial a number not shown on the page
    shown = {digits(m) for m in re.findall(r"\+?\d[\d\s().\-]{8,}\d", text)}
    shown_tail = {d[-10:] for d in shown if len(d) >= 10}
    for a in soup.select('a[href^="tel:"]'):
        raw = a["href"][4:]
        d = digits(raw)
        if digits(a.get_text())[-10:] == d[-10:]:
            continue  # the link's own label shows the number it dials
        if "%20" in raw[:4] or re.search(r"[a-z]", raw, re.I):
            out.append(F(15, "tel_malformed", f'{where}: href="tel:{raw}"',
                         f'One of the phone links on {domain} is malformed ("tel:{raw}"), so on some phones it won\'t dial.'))
        elif len(d) == 10 and digits(a.get_text()) and len(digits(a.get_text())) >= 10 and digits(a.get_text())[-10:] != d:
            shown_num = digits(a.get_text())[-10:]
            nice, shown_nice = f"({d[:3]}) {d[3:6]}-{d[6:]}", f"({shown_num[:3]}) {shown_num[3:6]}-{shown_num[6:]}"
            out.append(F(35, "tel_hidden", f'{where}: link shows {shown_nice} but dials {nice}',
                         f'The phone link on {domain} shows {shown_nice} but actually dials {nice}.'))
        elif len(d) == 10 and a.get_text(strip=True) and 0 < len(shown_tail) <= 2 and d not in shown_tail                 and d[:3] not in {s[:3] for s in shown_tail}:
            # only a real defect when the page prints a different number in another area code (DataTap pattern)
            nice = f"({d[:3]}) {d[3:6]}-{d[6:]}"
            out.append(F(35, "tel_hidden", f'{where}: "{a.get_text(strip=True)}" dials {nice}, not shown anywhere on page',
                         f'The "{a.get_text(strip=True) if len(a.get_text(strip=True)) > 2 else "call"}" link on {domain} dials {nice}, a number that isn\'t printed anywhere on the page.'))
    # 3. Contact email: template placeholder, on another domain, or free mail
    vis_text = text.lower()
    for raw in set(re.findall(r"\b(filler@godaddy\.com|[a-z0-9._-]+@(?:mysite|yoursite|yourdomain|example|domain|website)\.com)\b", vis_text)):
        out.append(F(30, "placeholder_email", f"{where}: shows {raw}",
                     f"Your website still lists {raw}, a placeholder address from the website template, as a contact email."))
    for e in set(m.lower() for m in EMAIL_RE.findall(html) if not re.search(r"\.(png|jpe?g|webp|svg|gif|avif|bmp|ico)$|@\d+x\.", m.lower()) and not JUNK_MAIL.search(m.lower())):
        ed = e.split("@")[1]
        if re.search(r"mysite|filler@|godaddy\.com$", e):
            continue  # reported above as a placeholder email
        if ed in FREE_MAIL:
            out.append(F(10, "free_mail", f"{where}: {e}", f"The contact address on {domain} is a {ed} account ({e})."))
        elif reg_domain(ed) != domain and not re.search(r"sentry|wixpress|example|domain\.com|schema|w3\.org", ed):
            out.append(F(12, "mail_mismatch", f"{where}: {e} vs site {domain}",
                         f"The contact email on {domain} is {e}, a different domain from the site, which is something people are taught to treat as phishing."))
    # 4. Placeholder / unfinished copy
    low = text.lower()
    for pat, label in PLACEHOLDER:
        m = re.search(pat, low)
        if m:
            i = m.start()
            snippet = text[max(0, i - 30): i + 40].strip()
            out.append(F(25, "placeholder", f'{where}: "...{snippet}..."',
                         f'{domain} still shows unfinished copy on the {where} ("{label or snippet}").'))
            break
    for img in soup.find_all("img", src=True):
        if re.search(r"revslider|lazy|data:image", img["src"], re.I):
            continue  # slider/lazy-load placeholders that JavaScript swaps out -- not a visible defect
        if re.search(r"dummy|placeholder|no[-_]?image|sample\.(png|jpe?g)", img["src"], re.I):
            out.append(F(25, "placeholder_img", f'{where}: <img src="{img["src"][:80]}">',
                         f"{domain} is showing a placeholder image ({img['src'].rsplit('/', 1)[-1]}) on the {where}."))
            break
    # 5. Outdated names
    for pat, term, why in OUTDATED:
        if re.search(pat, text):
            out.append(F(10, "outdated", f"{where}: mentions {term}",
                         f'{domain} still mentions {term}, and {why}.'))
    return out


def audit(lead: dict) -> dict:
    url = lead["website"]
    domain = reg_domain(url)
    res = {**lead, "domain": domain, "findings": [], "status": "ok", "emails": set(), "phones": set()}
    if lead.get("email"):
        res["emails"].add(lead["email"].lower())
    if not allowed(url):
        res["status"] = "robots.txt disallows -- check by hand"
        return res
    try:
        r, secs, ssl_ok = fetch(url)
    except requests.exceptions.SSLError:
        res["findings"].append(F(30, "bad_ssl", "SSL handshake fails",
                                 f"{domain} has a broken SSL certificate, so browsers block the page with a security warning."))
        return res
    except requests.RequestException as e:
        res["status"] = f"unreachable ({type(e).__name__})"
        res["findings"].append(F(20, "down", "site did not load", f"{domain} didn't load when I tried it."))
        return res
    html = r.text
    if PARKED.search(html[:20000]):
        host = urlparse(r.url).hostname or ""
        www = "https://www." + host if not host.startswith("www.") else "https://" + host[4:]
        snippet = PARKED.search(html).group(0)
        try:
            r2, secs2, ssl2 = fetch(www)
            if not r2.ok or PARKED.search(r2.text[:20000]):
                raise requests.RequestException
            res["findings"].append(F(30, "bare_domain_parked", f'{url} shows "{snippet}"; real site is at {www}',
                                     f'Typing {domain} without the "www" shows a hosting placeholder page ("{snippet}") instead of your site.'))
            r, secs, ssl_ok, html = r2, secs2, ssl2, r2.text
        except requests.RequestException:
            res["findings"].append(F(40, "parked", f'homepage shows "{snippet}"',
                                     f'{domain} currently shows a placeholder page ("{snippet}") instead of a website.'))
            return res
    if r.status_code in (403, 503) and re.search(r"just a moment|cf-chl|captcha|attention required", html, re.I):
        res["status"] = "bot-protected (Cloudflare) -- check by hand"
        return res
    if r.status_code >= 400:
        res["status"] = f"HTTP {r.status_code}"
        res["findings"].append(F(25, "http_error", f"homepage returned HTTP {r.status_code}",
                                 f"The homepage of {domain} returns an error ({r.status_code})."))
        return res
    final = r.url
    soup = BeautifulSoup(html, "html.parser")
    text = visible_text(soup)
    if not res.get("name") or res.get("source") == "DuckDuckGo":
        og = soup.find("meta", property="og:site_name")
        if og and og.get("content", "").strip().lower() in ("my site", "my wordpress site", "site title", "my blog", "my website"):
            res["findings"].append(F(15, "default_site_name", f'site name is still the template default "{og["content"]}"',
                                     f'{domain} is still named "{og["content"]}", the website builder default, so that is what shows when someone shares or bookmarks it.'))
            og = None
        res["name"] = (og.get("content") if og else "") or (domain.split(".")[0].replace("-", " ").title() if res.get("source") == "DuckDuckGo" else
            (soup.title.get_text(strip=True).split("|")[0] if soup.title else domain))
    f = res["findings"]

    # Site-wide checks
    if not soup.find("meta", attrs={"name": re.compile("viewport", re.I)}):
        f.append(F(30, "no_viewport", "no <meta name=viewport>",
                   f"{domain} has no mobile viewport tag, so on a phone it shows as a shrunken desktop page."))
    if final.startswith("http://"):
        f.append(F(20, "no_https", f"final URL {final}", f'{domain} loads without HTTPS, so Chrome marks it "Not secure".'))
    elif not ssl_ok:
        f.append(F(25, "bad_ssl", "SSL certificate error", f'{domain} has a broken SSL certificate, so browsers show a security warning before the page loads.'))
    if secs > 5:
        f.append(F(8, "slow", f"homepage took {secs:.1f}s", f"The {domain} homepage took {secs:.0f} seconds to load for me."))
    gen = soup.find("meta", attrs={"name": re.compile("generator", re.I)})
    gen = gen.get("content", "") if gen else ""
    m = re.search(r"WordPress (\d+)\.", gen)
    if re.search(r"FrontPage|Dreamweaver|iWeb|Publisher|Joomla! 1\.|Joomla! 2\.|Drupal 7", gen) or (m and int(m.group(1)) < 6):
        f.append(F(15, "old_cms", f"generator: {gen}", f"{domain} is built with {gen}, which is long out of date."))
    years = [int(b or a) for a, b in COPY_RE.findall(text)]
    if years and max(years) <= YEAR - 3:  # 2 years behind is normal; 3+ means nobody maintains the site
        f.append(F(25, "stale_copyright", f"footer copyright {max(years)}",
                   f"The footer on {domain} still says © {max(years)}."))
    elif not years and re.search(r"(©|copyright|�)\s*([.,|]|all rights)", text, re.I):
        f.append(F(12, "empty_copyright", "copyright line with no year", f"The copyright line on {domain} renders with an empty year."))
    head = (soup.title.get_text(" ", strip=True) if soup.title else "") + " " + \
        " ".join(h.get_text(" ", strip=True) for h in soup.find_all("h1"))
    m = re.search(r"coming soon|under construction|new website", head, re.I)
    if m:
        f.append(F(35, "coming_soon", f'title/H1: "{head.strip()[:80]}"',
                   f'The {domain} homepage headline still says "{m.group(0)}".'))
    if not soup.find("h1"):
        f.append(F(5, "no_h1", "no <h1> on homepage", f"The {domain} homepage has no main headline (H1) for Google to read."))
    title = soup.title.get_text(strip=True) if soup.title else ""
    if title.lower() in ("", "home", "homepage", "welcome"):
        f.append(F(5, "weak_title", f'title="{title}"', f'The {domain} homepage title is just "{title or "blank"}".'))

    f.extend(audit_page(final, soup, html, text, domain, "homepage"))

    # Contact page
    contact = None
    for a in soup.find_all("a", href=True):
        if re.search(r"contact|get-in-touch|enquir|inquir", a["href"] + " " + a.get_text(), re.I):
            u = urljoin(final, a["href"])
            if reg_domain(u) == domain:
                contact = u
                break
    pages = [(html, soup, text)]
    # Up to 4 high-intent internal pages (pricing, services, booking, about) -- where CTA and phone bugs hide
    extra = []
    for a in soup.find_all("a", href=True):
        u = urljoin(final, a["href"]).split("#")[0]
        if u.startswith("http") and reg_domain(u) == domain and u.rstrip("/") != final.rstrip("/") \
                and u != contact and u not in extra and KEY_PAGES.search(urlparse(u).path + " " + a.get_text()):
            extra.append(u)
    codes = {y["code"] for y in f}
    for u in extra[:4]:
        try:
            er, _, _ = fetch(u)
        except requests.RequestException:
            continue
        if not er.ok:
            continue
        es = BeautifulSoup(er.text, "html.parser")
        et = visible_text(es)
        pages.append((er.text, es, et))
        for x in audit_page(er.url, es, er.text, et, domain, urlparse(er.url).path or "/"):
            if x["code"] in ("dead_cta", "tel_hidden", "tel_malformed") or x["code"] not in codes:
                f.append(x)
                codes.add(x["code"])
    if contact and contact.rstrip("/") != final.rstrip("/"):
        try:
            cr, _, _ = fetch(contact)
            if cr.ok:
                cs = BeautifulSoup(cr.text, "html.parser")
                ct = visible_text(cs)
                pages.append((cr.text, cs, ct))
                f.extend(x for x in audit_page(contact, cs, cr.text, ct, domain, "contact page")
                         if x["code"] not in {y["code"] for y in f})
                if not (cs.find("form") or FORM_HINT.search(cr.text)) and not EMAIL_RE.search(cr.text):
                    f.append(F(20, "no_form", f"{contact}: no form, no email",
                               f"The contact page on {domain} has no form and no email address, only a phone number."))
            else:
                f.append(F(20, "contact_broken", f"{contact} -> HTTP {cr.status_code}",
                           f"The contact page on {domain} returns an error ({cr.status_code})."))
        except requests.RequestException:
            pass
    elif not contact:
        f.append(F(5, "no_contact_page", "no contact link found", f"I couldn't find a contact page linked from the {domain} homepage."))

    for h, s, t in pages:
        for e in EMAIL_RE.findall(h):
            e = e.lower()
            if not e.endswith((".png", ".jpg", ".webp", ".svg", ".gif")) and not JUNK_MAIL.search(e):
                res["emails"].add(e)
        for a in s.select('a[href^="tel:"]'):
            d = digits(a["href"][4:])
            if len(d) >= 10:
                res["phones"].add(d)

    city = (lead.get("city") or "").split(",")[0].strip().lower()
    res["local"] = (not city) or any(city in t.lower() for _, _, t in pages)
    res["final_url"] = final
    all_html = " ".join(h for h, _, _ in pages)

    # Chain: many location pages -> in-house team, won't hire a freelancer
    loc_links = {urljoin(final, a["href"]) for a in soup.find_all("a", href=True)
                 if re.search(r"/locations?/[^/]+", a["href"])}
    res["chain"] = len(loc_links) >= 10

    # Can they pay? Ad tracking installed (Google Ads / Meta pixel) and hiring
    res["ads_google"] = bool(re.search(r"AW-\d{6,}|googleadservices\.com|google_conversion", all_html))
    res["ads_meta"] = bool(re.search(r"connect\.facebook\.net/[^\"']*fbevents|fbq\(['\"]init", all_html))
    res["hiring"] = next((urljoin(final, a["href"]) for _, s, _ in pages for a in s.find_all("a", href=True)
                          if re.search(r"career|jobs?\b|join[- ]our[- ]team|we'?re[- ]hiring|employment", a["href"] + " " + a.get_text(), re.I)
                          and reg_domain(urljoin(final, a["href"])) == domain), "")

    # Owner / decision-maker from About/Team pages
    res["owner"] = find_owner(" ".join(t for _, _, t in pages))

    # New business? Domain age from public RDAP records
    res["domain_age_days"] = domain_age_days(domain)

    # Dedupe by code, keep highest points
    best = {}
    for x in f:
        k = (x["code"], x["evidence"]) if x["code"] in ("dead_cta", "outdated") else x["code"]
        if k not in best or x["points"] > best[k]["points"]:
            best[k] = x
    res["findings"] = sorted(best.values(), key=lambda x: -x["points"])
    res["alive"] = bool(years) and max(years) >= YEAR - 1
    return res


OWNER_RE = re.compile(
    r"(?:(Dr\.?\s+[A-Z][a-z]+(?:\s+[A-Z][a-zA-Z'\-]+){1,2})|([A-Z][a-z]+(?:\s+[A-Z]\.)?\s+[A-Z][a-zA-Z'\-]+))"
    r"\s*[,\-–—|:]?\s*(?:is\s+(?:the\s+)?)?(Founder|Co-Founder|Owner|Co-Owner|CEO|President|Principal|"
    r"Managing (?:Director|Partner|Broker)|Broker/Owner|Owner/Broker|Lead Dentist|DDS|DMD|Proprietor)")
NOT_NAME = re.compile(r"\b(Our|The|Meet|About|Contact|Read|Learn|Call|Book|Home|Services?|Team|View|Click|More|Get|Story|"
                      r"Mission|Welcome|Spa|Clinic|Dental|Medical|Studio|Salon|Group|Center|Centre|Company|Owned|Operated)\b")


def find_owner(text: str) -> str:
    for m in OWNER_RE.finditer(text):
        name = (m.group(1) or m.group(2)).strip()
        if not NOT_NAME.match(name) and len(name) < 40:
            return f"{name} ({m.group(3)})"
    return ""


CATEGORY = {
    # conversion: does the site turn visitors into customers?
    "dead_cta": "conversion", "tel_hidden": "conversion", "tel_malformed": "conversion", "no_form": "conversion",
    "contact_broken": "conversion", "no_contact_page": "conversion", "no_cta_mobile": "conversion",
    "no_tap_to_call": "conversion", "long_form": "conversion", "no_proof": "conversion", "popup": "conversion",
    # design: outdated or broken on phones
    "no_viewport": "design", "placeholder": "design", "placeholder_img": "design", "outdated": "design",
    "slow": "design", "old_cms": "design", "stale_copyright": "design", "empty_copyright": "design",
    "no_h1": "design", "coming_soon": "design", "h_scroll": "design", "small_text": "design",
    "tiny_targets": "design", "old_tech": "design", "table_layout": "design", "slider_hero": "design",
    "fixed_width": "design",
    # branding
    "free_mail": "branding", "weak_title": "branding", "default_site_name": "branding", "logo_blurry": "branding", "no_logo": "branding",
    "no_favicon": "branding", "no_og_image": "branding", "many_fonts": "branding", "default_font": "branding",
    "many_colors": "branding",
    # technical trust
    "mail_mismatch": "trust", "placeholder_email": "trust", "confirmed_dealbreaker": "conversion", "no_https": "trust", "bad_ssl": "trust", "parked": "trust",
    "bare_domain_parked": "trust", "down": "trust", "http_error": "trust",
}


# Severity decides the ranking. Counting problems does not.
#   deal = a customer can't book, call or trust the site at all     -> needed for Hot
#   conv = makes becoming a customer harder                          -> Warm
#   cosm = looks dated / sloppy, nobody is blocked                    -> Low (removed from the master tracker)
DEAL = {"dead_cta", "tel_hidden", "confirmed_dealbreaker", "parked", "bare_domain_parked", "bad_ssl", "no_https", "down", "http_error",
        "contact_broken", "coming_soon", "h_scroll", "no_viewport", "deep_broken_page"}
CONV = {"no_cta_mobile", "no_tap_to_call", "no_form", "popup", "long_form", "tel_malformed", "placeholder",
        "placeholder_img", "placeholder_email", "small_text", "deep_no_form", "deep_placeholder",
        "deep_h_scroll", "deep_broken_img", "fixed_width", "table_layout", "default_site_name", "seen_by_claude"}
SEV_RANK = {"deal": 0, "conv": 1, "cosm": 2}


def severity(x: dict) -> str:
    c = x["code"]
    if c in DEAL or (c == "deep_broken_link" and x["points"] >= 30):
        return "deal"
    if c == "slow":
        m = re.search(r"([\d.]+)\s*s", x["evidence"])
        return "conv" if m and float(m.group(1)) >= 10 else "cosm"
    return "conv" if c in CONV or c == "deep_broken_link" else "cosm"


def sort_findings(findings: list) -> list:
    """Most serious first: deal-breakers, then conversion problems, then cosmetic; points break ties."""
    for x in findings:
        x["severity"] = severity(x)
    return sorted(findings, key=lambda x: (SEV_RANK[x["severity"]], -x["points"]))


def category_scores(res: dict) -> dict:
    out = {"conversion": 0, "design": 0, "branding": 0, "trust": 0}
    for x in res["findings"]:
        out[CATEGORY.get(x["code"], "design")] += x["points"]
    return {k: min(v, 100) for k, v in out.items()}


def tags(res: dict) -> list:
    t = []
    age = res.get("domain_age_days")
    if (age is not None and age <= 365) or res.get("new_hint"):  # map-added date alone is too weak for sites
        t.append("New business")
    if not (res.get("ads_google") or res.get("ads_meta")):
        t.append("Ad-ready")
    if not res.get("local", True):
        t.append(f"Not based in {(res.get('city') or '').split(',')[0]}")
    return t


def score(res: dict) -> int:
    s = sum(x["points"] for x in res["findings"][:8])
    if res["emails"]:
        s += 10  # reachable
    if res.get("alive"):
        s += 5   # maintained site -> the defects are live and someone owns it
    if res.get("ads_google") or res.get("ads_meta"):
        s += 10  # paying for traffic that lands on this site -- budget exists (bonus only)
    if res.get("hiring"):
        s += 5   # growing
    return s
