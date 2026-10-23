"""Free lead sources: OpenStreetMap (Nominatim + Overpass), DuckDuckGo HTML search, RDAP domain age."""
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlparse, parse_qs, unquote

import requests
from bs4 import BeautifulSoup

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
OSM_UA = "generate-leads/2.0 (small business website audit tool)"
OVERPASS = ("https://overpass-api.de/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter",
            "https://maps.mail.ru/osm/tools/overpass/api/interpreter")

# Directories, marketplaces, platforms and media -- never a business's own site.
BLOCKED = {
    "linkedin", "twitter", "x", "youtube", "tiktok", "pinterest", "threads",
    "yellowpages", "bbb", "clutch", "expertise", "upcity", "thumbtack", "angi", "angieslist",
    "homeadvisor", "houzz", "nextdoor", "mapquest", "tripadvisor", "indeed", "glassdoor", "zillow",
    "realtor", "redfin", "trulia", "avvo", "justia", "findlaw", "lawyers", "martindale", "superlawyers",
    "zocdoc", "healthgrades", "opentable", "doordash", "ubereats", "grubhub", "reddit", "quora",
    "wikipedia", "google", "bing", "duckduckgo", "apple", "amazon", "cloudtango", "mspdatabase",
    "goodfirms", "designrush", "manta", "chamberofcommerce", "alignable", "birdeye", "porch", "bark",
    "crunchbase", "zoominfo", "dnb", "buzzfile", "bizapedia", "opencorporates", "foursquare",
    "superpages", "local", "merchantcircle", "cylex", "hotfrog", "n49", "brownbook", "ezlocal",
    "dexknows", "fixr", "forbes", "nerdwallet", "upwork", "fiverr", "medium", "wordpress", "wix",
    "squarespace", "godaddy", "github", "techbehemoths", "sortlist", "themanifest", "trustpilot",
    "yellowbook", "citysearch", "showmelocal", "storeboard", "mapcarta", "waze", "patch",
    "bizjournals", "prnewswire", "businesswire", "ziprecruiter", "simplyhired", "elioplus",
    "threebestrated", "topratedlocal", "bestprosintown", "bayut", "propertyfinder", "zameen", "graana",
    "rightmove", "zoopla", "dubizzle", "olx", "groupon", "eventbrite", "allevents", "timeout", "yahoo",
    "msn", "cnn", "nytimes", "usnews", "craigslist", "ebay", "etsy", "shopify", "booking", "expedia",
    "hotels", "agoda", "airbnb", "vrbo", "investopedia", "healthline", "webmd",
}
# Big multi-location brands: they have in-house teams and won't hire a freelancer.
CHAINS = {
    "aspendental", "heartland", "pacificdental", "westerndental", "coastdental", "smiledirectclub",
    "mcdonalds", "starbucks", "subway", "chipotle", "dominos", "pizzahut", "kfc", "wendys", "tacobell",
    "kw", "kellerwilliams", "remax", "coldwellbanker", "century21", "sothebysrealty", "compass", "exprealty",
    "bhhs", "hrblock", "jacksonhewitt", "rotorooter", "mrrooter", "servpro", "servicemaster", "geeksquad",
    "bestbuy", "planetfitness", "anytimefitness", "orangetheory", "lafitness", "24hourfitness", "goldsgym",
    "supercuts", "greatclips", "sportclips", "jiffylube", "midas", "meineke", "firestonecompleteautocare",
    "pepboys", "valvoline", "banfield", "vcahospitals", "petsmart", "thejoint", "massageenvy",
    "waxcenter", "handandstone", "regus", "ups", "fedex", "staples", "walgreens", "cvs", "walmart",
    "target", "costco", "homedepot", "lowes", "verizon", "att", "tmobile", "statefarm", "allstate",
    "edwardjones", "ameriprise", "wellsfargo", "chase", "bankofamerica", "mrelectric", "mrhandyman",
    "onehourheating", "aireserv", "benjaminfranklinplumbing", "sunbeltrentals", "rescuecom",
}
SOCIAL = re.compile(r"^https?://(?:www\.|m\.|[a-z]{2}-[a-z]{2}\.)?(facebook\.com|instagram\.com|yelp\.[a-z.]+)/(.+)$", re.I)
SOCIAL_SKIP = re.compile(r"^(search|groups?|events?|pages/category|hashtag|explore|p/|reel|watch|marketplace|"
                         r"login|sharer|dialog|people|public|places|topic|c/|nearme|find_desc|search_desc|list|"
                         r"collection|best_|top10)", re.I)
LISTICLE = re.compile(r"\b(top \d+|best \d+|\d+ best|list of|near me|reviews? of|compare|directory|"
                      r"the \d+ |\d+ top)\b", re.I)
SECOND_LEVEL = {"co", "com", "org", "net", "gov", "edu", "ac"}
NEW_QUERIES = ["now open {q} {city}", "grand opening {q} {city}", "new {q} {city}"]


def reg_domain(url: str) -> str:
    host = (urlparse(url if "//" in url else "//" + url).hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in SECOND_LEVEL and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def label(domain: str) -> str:
    return domain.split(".")[0].replace("-", "")


MEDIA = re.compile(r"news|^k[a-z]{3}$|^w[a-z]{3}$|tv$|radio|magazine|times|post$|journal|tribune|herald|gazette|"
                   r"happening|events?$|guide$|weekly|daily|blog$|chronicle|press$|observer|review$")


def is_business_site(url: str) -> bool:
    d = reg_domain(url)
    if MEDIA.search(label(d)):
        return False
    if not d or "." not in d:
        return False
    if d.endswith((".gov", ".edu", ".mil")) or ".gov." in d or ".edu." in d:
        return False
    return label(d) not in BLOCKED and label(d) not in CHAINS and label(d) not in {"facebook", "instagram", "yelp"}


def social_profile(url: str):
    """A single business's own Facebook/Instagram/Yelp page -> (platform, clean url), else None."""
    m = SOCIAL.match(url)
    if not m:
        return None
    platform, path = m.group(1).split(".")[0].lower(), m.group(2)
    if SOCIAL_SKIP.match(path):
        return None
    if platform == "yelp":
        if not path.startswith("biz/"):
            return None
        path = path.split("?")[0]
    else:
        path = path.split("?")[0].split("/")[0]
        if not path or path in ("profile.php", "pg"):
            return None
    return platform.title(), f"https://www.{m.group(1).lower()}/{path}".rstrip("/")


def domain_age_days(domain: str):
    """Days since the domain was registered, from public RDAP records. None if unknown."""
    try:
        r = requests.get(f"https://rdap.org/domain/{domain}", timeout=15, headers={"User-Agent": OSM_UA})
        if not r.ok:
            return None
        for ev in r.json().get("events", []):
            if ev.get("eventAction") == "registration":
                dt = datetime.fromisoformat(ev["eventDate"].replace("Z", "+00:00"))
                return (datetime.now(timezone.utc) - dt).days
    except (requests.RequestException, ValueError, KeyError):
        pass
    return None


# ---------------- OpenStreetMap ----------------
def geocode(city: str):
    r = requests.get("https://nominatim.openstreetmap.org/search",
                     params={"q": city, "format": "json", "limit": 1},
                     headers={"User-Agent": OSM_UA}, timeout=30)
    r.raise_for_status()
    data = r.json()
    if not data:
        return None
    s, n, w, e = map(float, data[0]["boundingbox"])
    return s, w, n, e


def overpass(q: str):
    for endpoint in OVERPASS:
        try:
            r = requests.post(endpoint, data={"data": q}, headers={"User-Agent": OSM_UA}, timeout=120)
            if r.ok:
                return r.json().get("elements", [])
        except (requests.RequestException, ValueError):
            continue
    return None


def osm_leads(city: str, tags: list, log=print, name_filter=None):
    """Returns (sites, no_site). Businesses tagged with the niche; those without a website go to no_site."""
    if not tags:
        return [], []
    time.sleep(1)  # Nominatim policy: max 1 request/second
    try:
        bbox = geocode(city)
    except requests.RequestException:
        bbox = None
    if not bbox:
        log(f"  [map] could not find '{city}' on the map")
        return [], []
    b = ",".join(str(x) for x in bbox)
    q = "[out:json][timeout:90];(" + "".join(f'nwr["{k}"="{v}"]["name"]({b});' for k, v in tags) + ");out tags meta center;"
    els = overpass(q)
    if els is None:
        log("  [map] map service busy, skipping (search results still used)")
        return [], []
    sites, no_site = [], []
    now = datetime.now(timezone.utc)
    for el in els:
        t = el.get("tags", {})
        name = t.get("name", "")
        if name_filter and not re.search(name_filter, name, re.I):
            continue
        if re.sub(r"[^a-z0-9]", "", name.lower()) in CHAINS or t.get("brand:wikidata"):
            continue  # branded chain location
        added_days = None
        if el.get("version") == 1 and el.get("timestamp"):
            added_days = (now - datetime.fromisoformat(el["timestamp"].replace("Z", "+00:00"))).days
        base = {
            "name": name, "phone": t.get("phone") or t.get("contact:phone", ""),
            "email": t.get("email") or t.get("contact:email", ""), "city": city, "source": "OpenStreetMap",
            "address": " ".join(x for x in (t.get("addr:housenumber"), t.get("addr:street")) if x),
            "map_added_days": added_days,
        }
        site = t.get("website") or t.get("contact:website") or t.get("url")
        if site and is_business_site(site):
            sites.append({**base, "website": site if site.startswith("http") else "https://" + site})
        elif not site:
            social = t.get("contact:facebook") or t.get("facebook") or t.get("contact:instagram") or t.get("instagram") or ""
            if social and not social.startswith("http"):
                social = "https://www.facebook.com/" + social.lstrip("@")
            if base["phone"] or social:
                no_site.append({**base, "website": "", "profile": social,
                                "platform": "Facebook" if "facebook" in social else ("Instagram" if social else "")})
    log(f"  [map] {len(sites)} with websites, {len(no_site)} without")
    return sites, no_site


# ---------------- DuckDuckGo ----------------
class SearchBlocked(Exception):
    pass


def ddg_search(query: str, pages: int = 2) -> list:
    """DuckDuckGo's no-JS HTML endpoint. Stops (never retries or bypasses) if DDG shows a challenge."""
    results, form = [], {"q": query, "kl": "us-en"}
    for _ in range(pages):
        r = requests.post("https://html.duckduckgo.com/html/", data=form,
                          headers={"User-Agent": UA, "Referer": "https://html.duckduckgo.com/"}, timeout=30)
        if r.status_code != 200 or "anomaly" in r.text.lower() or "challenge" in r.text.lower()[:5000]:
            raise SearchBlocked(query)
        soup = BeautifulSoup(r.text, "html.parser")
        for res in soup.select("div.result"):
            a = res.select_one("a.result__a")
            if not a:
                continue
            href = a.get("href", "")
            if "uddg=" in href:
                href = unquote(parse_qs(urlparse(href).query).get("uddg", [""])[0])
            snip = res.select_one(".result__snippet")
            if href.startswith("http"):
                results.append((a.get_text(" ", strip=True), href, snip.get_text(" ", strip=True) if snip else ""))
        nxt = soup.select_one("div.nav-link form")
        if not nxt:
            break
        form = {i.get("name"): i.get("value", "") for i in nxt.select("input[name]")}
        time.sleep(2.5)
    return results


def clean_name(title: str) -> str:
    name = re.split(r"\s[|\-–—:·]\s", title)[0].strip()
    return re.sub(r"\s*[-|]\s*(Facebook|Instagram|Yelp)$", "", name, flags=re.I)


def search_leads(city: str, queries: list, include_new=True, log=print):
    """Returns (sites, no_site). Single-business social pages are kept as no-website leads."""
    sites, no_site = [], []
    plan = [(f"{q} {city}", False) for q in queries]
    if include_new:
        plan += [(nq.format(q=queries[0], city=city), True) for nq in NEW_QUERIES]
    for full, is_new_query in plan:
        try:
            hits = ddg_search(full, pages=1 if is_new_query else 2)
        except SearchBlocked:
            log("  [search] DuckDuckGo paused us -- stopping search for this run (results so far are kept)")
            break
        except requests.RequestException as e:
            log(f"  [search] '{full}' failed: {type(e).__name__}")
            continue
        kept = 0
        for title, url, snippet in hits:
            if LISTICLE.search(title):
                continue
            new_hint = bool(re.search(r"now open|grand opening|newly opened|just opened|opening soon|coming soon",
                                      title + " " + snippet, re.I))
            sp = social_profile(url)
            if sp and (len(clean_name(title)) > 45 or re.search(r"[!?]|\.\.\.|…|ready to|get ready|opening", clean_name(title), re.I)):
                sp = None  # title is a post, not a business name -- can't tell who it is
            if sp:
                no_site.append({"name": clean_name(title), "website": "", "profile": sp[1], "platform": sp[0],
                                "phone": "", "email": "", "city": city, "source": "DuckDuckGo",
                                "new_hint": new_hint})
                kept += 1
                continue
            if not is_business_site(url):
                continue
            sites.append({"name": "", "website": f"https://{urlparse(url).hostname}/", "phone": "", "email": "",
                          "city": city, "source": "DuckDuckGo", "new_hint": new_hint and is_new_query})
            kept += 1
        log(f"  [search] '{full}': {kept} kept")
        time.sleep(3)
    return sites, no_site
