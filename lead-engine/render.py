"""Real-browser checks: opens each site in headless Chromium at phone and desktop size,
takes screenshots, and measures what a visitor actually experiences."""
import re
from pathlib import Path

from audit import F

MEASURE_JS = r"""
() => {
  const vw = innerWidth, vh = innerHeight;
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity) > 0.05; };
  const txt = e => ((e.innerText || e.value || e.getAttribute('aria-label') || '') + '').trim();
  const ctaRe = /(book|schedule|appointment|quote|estimate|contact|call|get started|consult|request|enquir|inquir|order|reserve|buy|sign up|free|apply|join|visit|shop|menu)/i;
  const clickables = [...document.querySelectorAll('a,button,input[type=submit],[role=button]')].filter(vis);
  const ctaAbove = clickables.filter(e => { const r = e.getBoundingClientRect();
    return r.top < vh && r.bottom > 0 && ctaRe.test(txt(e)) && txt(e).length < 40; }).map(txt).slice(0, 5);
  const tel = [...document.querySelectorAll('a[href^="tel:"]')];
  // any way to call counts: a tel: link, a "Call" button, or a visible number in the first two screens
  const phoneRe = /\(?\d{3}\)?[\s.\-]\d{3}[\s.\-]\d{4}/;
  const callish = clickables.filter(e => e.getBoundingClientRect().top < vh * 2 &&
    (/\bcall\b|phone|text us/i.test(txt(e)) || phoneRe.test(txt(e)))).length;
  const numberShown = [...document.querySelectorAll('header *, body *')].some(e => e.children.length === 0 && vis(e) &&
    e.getBoundingClientRect().top < vh * 2 && phoneRe.test(e.textContent || ''));
  const telVisible = tel.filter(vis).length + callish + (numberShown ? 1 : 0);
  const telAbove = tel.filter(e => vis(e) && e.getBoundingClientRect().top < vh).length;
  const hscroll = document.documentElement.scrollWidth > vw + 8;
  let small = 0, total = 0;
  for (const e of document.querySelectorAll('main p, article p, section p, p, li, td, dd')) {
    if (!vis(e) || e.closest('nav,footer,header,[aria-hidden="true"]')) continue;
    const r = e.getBoundingClientRect(); if (r.top > vh * 3 || r.left < -5 || r.right > vw + 5) continue;
    const t = (e.innerText || '').trim(); if (t.length < 40) continue;
    total++; if (parseFloat(getComputedStyle(e).fontSize) < 12) small++; if (total > 60) break; }
  const tiny = clickables.filter(e => { const r = e.getBoundingClientRect();
    return r.top < vh * 3 && txt(e).length > 1 && (r.height < 28 || r.width < 28); }).length;
  const popups = [...document.querySelectorAll('body *')].filter(e => { const s = getComputedStyle(e);
    if (s.position !== 'fixed' || !vis(e) || /nav|menu|header|drawer|offcanvas|sidebar/i.test((e.className || '') + ' ' + (e.id || '') + ' ' + e.tagName)) return false;
    const r = e.getBoundingClientRect();
    const iw = Math.max(0, Math.min(r.right, vw) - Math.max(r.left, 0)), ih = Math.max(0, Math.min(r.bottom, vh) - Math.max(r.top, 0));
    const bg = s.backgroundColor; const solid = bg && bg !== 'transparent' && !/rgba\(.*, ?0\)$/.test(bg);
    const z = parseInt(s.zIndex) || 0, txtLen = (e.innerText || '').trim().length;
    return iw * ih > 0.45 * vw * vh && solid && z >= 10 && txtLen > 15 &&
      !!e.querySelector('form, button, [class*="close" i], [aria-label*="close" i], [aria-modal="true"]') ; }).length;
  const bodyLen = document.body ? document.body.innerText.trim().length : 0;
  const geo = /not available in your (region|country)|not available in your location|unavailable in your region/i.test(document.body ? document.body.innerText.slice(0, 600) : '');
  const blocked = geo || bodyLen < 150 || /403 forbidden|502 bad gateway|service unavailable|just a moment|verify you are human|checking your browser|attention required|access denied|cf-chl/i.test(document.title + ' ' + (document.body ? document.body.innerText.slice(0, 600) : ''));
  const forms = [...document.forms].map(f => [...f.querySelectorAll('input,select,textarea')]
    .filter(i => !['hidden','submit','button','checkbox','radio'].includes(i.type) && vis(i)).length).filter(n => n > 0);
  const body = document.body ? document.body.innerText : '';
  const proof = /testimonial|reviews?\b|what (our )?(clients|customers|patients|people) (are )?say|★|⭐|5\.0|google rating|trusted by|rated/i.test(body);
  const fonts = new Set(), colors = new Set();
  for (const e of [...document.querySelectorAll('h1,h2,h3,p,a,button,li')].filter(vis).slice(0, 400)) {
    const s = getComputedStyle(e);
    fonts.add(s.fontFamily.split(',')[0].replace(/["']/g, '').trim().toLowerCase());
    colors.add(s.color); }
  const logoEl = [...document.querySelectorAll('header img, header svg, img, svg')].find(e => {
    const id = [e.getAttribute('class'), e.getAttribute('id'), e.getAttribute('alt'), e.getAttribute('src'),
      e.parentElement && e.parentElement.getAttribute('class'), e.closest('a') && e.closest('a').getAttribute('class')].join(' ');
    return /logo|brand/i.test(id) && vis(e); });
  let logo = null;
  if (logoEl) { const r = logoEl.getBoundingClientRect();
    logo = { tag: logoEl.tagName.toLowerCase(), nw: logoEl.naturalWidth || 0, nh: logoEl.naturalHeight || 0,
             w: Math.round(r.width), h: Math.round(r.height), src: (logoEl.currentSrc || logoEl.getAttribute('src') || '').slice(0, 160) }; }
  const jq = window.jQuery && jQuery.fn && jQuery.fn.jquery || null;
  let bs = null; try { bs = (window.bootstrap && bootstrap.Tooltip && bootstrap.Tooltip.VERSION) ||
    (window.jQuery && jQuery.fn.tooltip && jQuery.fn.tooltip.Constructor && jQuery.fn.tooltip.Constructor.VERSION) || null; } catch (e) {}
  const tableLayout = [...document.querySelectorAll('table')].filter(t => t.getBoundingClientRect().width > vw * 0.7 &&
    t.querySelector('table, nav, form, img')).length;
  const slider = !!document.querySelector('.carousel,.slick-slider,.swiper,.rev_slider,rs-module,.flexslider,.owl-carousel,.nivoSlider,.cycle-slideshow,.camera_wrap');
  const firstHeading = (document.querySelector('h1,h2') || {}).innerText || '';
  const nav = performance.getEntriesByType('navigation')[0];
  return { blocked, geo, vw, vh, ctaAbove, telVisible, telAbove, hscroll, small, total, tiny, popups, forms, proof,
           fonts: [...fonts].filter(Boolean), colors: colors.size, logo, jq, bs, tableLayout, slider,
           favicon: !!document.querySelector('link[rel~="icon"]'),
           ogImage: !!document.querySelector('meta[property="og:image"]'),
           pageWidth: document.documentElement.scrollWidth, firstHeading: firstHeading.slice(0, 120),
           loadMs: nav ? Math.round(nav.loadEventEnd || nav.domContentLoadedEventEnd) : null };
}
"""
DEFAULT_FONTS = {"times new roman", "times", "arial", "helvetica", "verdana", "tahoma", "georgia", "serif",
                 "sans-serif", "comic sans ms", "trebuchet ms", "courier new"}


def _version_lt(v, major, minor=0):
    try:
        parts = [int(x) for x in re.findall(r"\d+", v)[:2]] + [0]
        return (parts[0], parts[1]) < (major, minor)
    except (ValueError, IndexError):
        return False


def findings_from(m, d, domain):
    """m = mobile metrics, d = desktop metrics."""
    out = []
    if not m["ctaAbove"]:
        out.append(F(25, "no_cta_mobile", "no call-to-action button on the first phone screen",
                     f"On a phone, the first screen of {domain} has no button to book, call or get in touch."))
    if m["telVisible"] == 0 and not m["ctaAbove"]:  # a working booking/contact button is enough
        out.append(F(15, "no_tap_to_call", "no call button, phone link or phone number on the first two phone screens",
                     f"On a phone, the first two screens of {domain} show no phone number or call button."))
    if m["hscroll"]:
        out.append(F(25, "h_scroll", f"page is {m['pageWidth']}px wide on a {m['vw']}px phone screen",
                     f"On a phone, {domain} scrolls sideways; the page is wider than the screen."))
    if m["total"] >= 5 and m["small"] / m["total"] > 0.4:
        out.append(F(15, "small_text", f"{m['small']}/{m['total']} text blocks under 13px on mobile",
                     f"Most of the text on {domain} is too small to read on a phone without zooming."))
    if m["tiny"] >= 8:
        out.append(F(10, "tiny_targets", f"{m['tiny']} buttons/links smaller than 28px on mobile",
                     f"Many of the links and buttons on {domain} are too small to tap accurately on a phone."))
    if m["popups"]:
        out.append(F(15, "popup", "a popup covers most of the phone screen on arrival",
                     f"On a phone, a popup covers most of {domain} before visitors can see anything."))
    if m["forms"] and max(m["forms"]) >= 9:
        out.append(F(10, "long_form", f"form with {max(m['forms'])} fields",
                     f"The enquiry form on {domain} asks for {max(m['forms'])} fields, which is a lot to fill in on a phone."))
    if not m["proof"]:
        out.append(F(12, "no_proof", "no reviews, testimonials or ratings on the homepage",
                     f"The {domain} homepage shows no reviews or testimonials, so a first-time visitor has nothing to trust."))
    if d["pageWidth"] and d["vw"] - d["pageWidth"] > 300:
        out.append(F(15, "fixed_width", f"fixed {d['pageWidth']}px layout on a {d['vw']}px screen",
                     f"{domain} is a fixed-width layout from the older web; on a modern screen it sits in a narrow column."))
    old = []
    if d["jq"] and _version_lt(d["jq"], 1, 12):
        old.append(f"jQuery {d['jq']}")
    if d["bs"] and _version_lt(d["bs"], 4):
        old.append(f"Bootstrap {d['bs']}")
    if old:
        out.append(F(10, "old_tech", ", ".join(old), f"{domain} runs on {' and '.join(old)}, which dates the site to roughly 2014–2016."))
    if d["tableLayout"]:
        out.append(F(15, "table_layout", "page laid out with HTML tables",
                     f"{domain} is laid out with tables, a 2000s technique, which is why it breaks on phones."))
    if d["slider"]:
        out.append(F(8, "slider_hero", "rotating slider/carousel",
                     f"{domain} leads with a rotating slider, which most visitors scroll past before the message lands."))
    if d["loadMs"] and d["loadMs"] > 6000:
        out.append(F(10, "slow", f"page fully loaded in {d['loadMs'] / 1000:.1f}s",
                     f"{domain} took {d['loadMs'] / 1000:.0f} seconds to fully load for me."))
    # Branding
    lg = d["logo"]
    if not lg:
        out.append(F(10, "no_logo", "no identifiable logo in the page header",
                     f"I couldn't find a clear logo on {domain}; the brand isn't anchored anywhere on the page."))
    elif lg["tag"] == "img" and lg["nw"] and lg["w"] and lg["nw"] < lg["w"] * 0.9:
        out.append(F(15, "logo_blurry", f"logo image {lg['nw']}px wide shown at {lg['w']}px",
                     f"The logo on {domain} is a small image stretched larger than its real size, so it looks blurry."))
    if not d["favicon"]:
        out.append(F(5, "no_favicon", "no browser-tab icon", f"{domain} has no browser-tab icon, just a blank page symbol."))
    if not d["ogImage"]:
        out.append(F(5, "no_og_image", "no share image (og:image)",
                     f"When someone shares {domain} on WhatsApp or Facebook, no preview image shows."))
    fonts = [f for f in d["fonts"] if f not in ("inherit", "")]
    if len(fonts) >= 5:
        out.append(F(8, "many_fonts", f"{len(fonts)} different fonts: {', '.join(fonts[:6])}",
                     f"{domain} uses {len(fonts)} different fonts, so the brand doesn't look consistent."))
    elif fonts and all(f in DEFAULT_FONTS for f in fonts):
        out.append(F(8, "default_font", f"only default system fonts: {', '.join(fonts)}",
                     f"{domain} uses only default system fonts ({fonts[0].title()}), which reads as a template, not a brand."))
    if d["colors"] >= 14:
        out.append(F(5, "many_colors", f"{d['colors']} different text colours", f"{domain} uses {d['colors']} different text colours."))
    return out


class Browser:
    def __init__(self):
        from playwright.sync_api import sync_playwright
        self.pw = sync_playwright().start()
        self.browser = self.pw.chromium.launch()
        dev = self.pw.devices["iPhone 13"]
        self.mobile = self.browser.new_context(**{k: v for k, v in dev.items() if k != "default_browser_type"})
        self.desktop = self.browser.new_context(viewport={"width": 1440, "height": 900})

    def check(self, url: str, domain: str, shots: Path):
        """Returns (findings, info). Never raises; failures come back as info['error']."""
        info = {"shot_mobile": "", "shot_desktop": ""}
        metrics = {}
        try:
            for name, ctx in (("mobile", self.mobile), ("desktop", self.desktop)):
                page = ctx.new_page()
                page.set_default_timeout(15000)
                try:
                    resp = page.goto(url, wait_until="domcontentloaded", timeout=20000)
                    if resp and resp.status >= 400:
                        info["blocked"] = True
                        info["http_status"] = resp.status
                        try:
                            body = page.inner_text("body", timeout=3000)[:600]
                        except Exception:
                            body = ""
                        info["geo"] = bool(re.search(r"not available in your (region|country|location)", body, re.I))
                        page.close()
                        return [], info
                    page.wait_for_load_state("load", timeout=6000)
                except Exception:
                    pass  # partial load is still worth measuring
                page.wait_for_timeout(1200)
                metrics[name] = page.evaluate(MEASURE_JS)
                fp = shots / f"{domain}_{name}.jpg"
                page.screenshot(path=str(fp), full_page=False, type="jpeg", quality=70)
                info[f"shot_{name}"] = str(fp)
                page.close()
        except Exception as e:
            info["error"] = f"{type(e).__name__}: {str(e)[:120]}"
            return [], info
        info["first_heading"] = metrics["desktop"].get("firstHeading", "")
        if metrics["desktop"].get("blocked") or metrics["mobile"].get("blocked"):
            info["blocked"] = True
            info["geo"] = metrics["desktop"].get("geo") or metrics["mobile"].get("geo")
            return [], info
        return findings_from(metrics["mobile"], metrics["desktop"], domain), info

    def close(self):
        try:
            self.browser.close()
            self.pw.stop()
        except Exception:
            pass
