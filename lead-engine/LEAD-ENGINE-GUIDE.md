# /generate-leads: user guide

*Version 2.0 · 14-Oct-2026*

Finds businesses that need website, branding, UI/UX or ads work, proves what's wrong with
their site, and adds them to one master tracker. It costs $0 to run.

---

## 1. How to run it

**In Claude Code (recommended):** type this in any folder.

```
/generate-leads dentist Boise, ID
/generate-leads law firm London
/generate-leads real estate Lahore, Karachi
/generate-leads roofing Austin, TX --limit 100
/generate-leads restaurant Dubai --no-review
```

Claude runs the tool, looks at the top 10 leads, confirms the problems, writes the opening lines and
gives you a short summary. `--no-review` skips Claude's part, so the run uses no Claude usage at all.

**Without Claude (fully free, same tool):**

```bash
cd "D:\Claude\Cold Emailing\lead-engine"
python generate_leads.py dentist "Boise, ID"
python generate_leads.py "real estate" Lahore Karachi --limit 80
python generate_leads.py --urls my_sites.txt
python generate_leads.py --list-niches
```

| Option | What it does |
|---|---|
| `--limit 100` | Check up to 100 websites (default 60) |
| `--no-review` | (Claude command) skip the visual review |
| `--no-browser` | Skip the real-browser checks: faster, fewer findings |
| `--no-search` | Use map data only and skip DuckDuckGo (if search is rate-limiting you) |
| `--include-known` | Don't skip businesses already in the master tracker |
| `--urls file.txt` | Check your own list of sites (one per line) |

**Preset business types:** msp, lawyer, accountant, dentist, realestate, property, medspa, salon,
roofing, plumber, hvac, electrician, construction, autorepair, restaurant, gym, vet, chiropractor.
Anything else works as plain text ("wedding photographer").

---

## 2. What happens in a run

**Step 1: Find businesses** (free)
- Searches DuckDuckGo and OpenStreetMap for the business type in each city.
- Runs extra searches for **new businesses** ("now open", "grand opening", "new … in city").
- Removes directories, marketplaces and "Top 10" articles.
- **Keeps** a single business's own Facebook, Instagram or Yelp page as a **No website** lead.
- Removes big national chains (they have in-house teams).
- Labels businesses whose site never mentions the city as "Not based in X", without lowering their score.
- Skips anyone already in `leads-master.xlsx`.

**Step 2: Check each website** (free, about 2–4 minutes per 25 sites)
- Reads the homepage, contact page and up to 4 key pages (pricing, services, booking, about).
- Opens the site in a real browser at **phone and desktop size** and saves screenshots.
- Checks four areas:

| Area | Checks |
|---|---|
| **Conversion** | No action button on the first phone screen, no tap-to-call, buttons that go nowhere, phone links that dial a different number, no contact form, very long forms, no reviews or testimonials, popups covering the page |
| **Design** | No mobile layout, sideways scrolling on phones, text too small, buttons too small to tap, fixed-width or table layouts, old frameworks, rotating slider heroes, slow loading, old © year, "coming soon" or placeholder text |
| **Branding** | Blurry, stretched or missing logo, site still named "My Site", no browser-tab icon, no share image, too many fonts or colours, only default fonts, Gmail or Yahoo as the business email |
| **Trust** | Broken SSL / "Not secure", hosting placeholder pages, contact email on another domain |

**Step 3: Can they pay? Who do you talk to?** (free)
- **Ads:** detects Google Ads or Meta ad tracking on the site, and links each business to Google's
  ad transparency page. Running ads is a **bonus** (+10 points); no ads gets the tag **Ad-ready**,
  which is a pitch of its own.
- **Hiring:** finds careers or jobs pages.
- **Owner's name and title** from the About or Team pages, e.g. "Dr. Lynn Blaisdell (DDS)".
- **Domain age** from public registration records. A domain under a year old gets the tag **New business**.

**Step 4: Claude's visual review** (top 10, your Claude usage)
- Looks at the screenshots and scores 6 things from 1 to 5 (first impression, how dated it looks, clarity,
  trust, brand, ease of becoming a customer).
- Clicks the risky findings in a real browser and **removes false alarms**.
- Opens up to 5 "Check by hand" sites as a normal visitor. If a bot check, captcha or access-denied page
  appears, it stops and leaves that site for you.
- Writes a short critique and a natural one-sentence opening line.
- Compares each lead with the cleanest local competitor from the same run.

---

## 3. What you get

Each run creates a folder: `lead-engine\output\<type>_<city>_<DD-Mon-YYYY>_<time>\`

| File | What it is |
|---|---|
| `leads_….xlsx` | Tabs: **Top leads** · **New businesses** · **No website** · **All checked** · **How to use** |
| `contacts_….csv` | Hot, Warm and New-business leads that have an email, ready for Instantly, Smartlead or Gmail mail-merge (the `personalization` column = opening line) |
| `screenshots\` | Phone and desktop screenshot for every site |
| `run.json`, `review_todo.json`, `review_results.json` | Working files the tool and Claude use; ignore them |

**Columns in Top leads:** Rank, Group, Business, Website, Owner, Email, Phone, City, Score,
Conversion/Design/Branding/Trust scores, Tags, Biggest problem, All problems with proof, Claude's critique,
Visual scores, Opening line, Competitor, Ads tracking on site, Check ads (link), Hiring, Phone screenshot,
Desktop screenshot, Date found.

**Groups**

**How leads are ranked: by how serious the worst problem is, never by how many problems there are.**

| Severity | Examples | Leads to |
|---|---|---|
| **Deal-breaker**: a customer can't book, call or trust the site | Booking/call button does nothing or leads to an error, phone link dials a different number, site down / parked / "Not secure", page runs off the screen on phones, no mobile layout | **Hot** |
| **Conversion problem**: booking is harder than it should be | No booking/contact button on the first phone screen (and no call option either), contact page with no form, popup covering the page, template placeholder email (filler@godaddy.com, info@mysite.com), page takes 10s+ to load | **Warm** |
| **Cosmetic**: looks dated, nobody is blocked | © year 3+ years old, no reviews on the homepage, fonts, no share image, email on a sister company's domain | **Low** (not kept in the master tracker) |

Claude confirms deal-breakers by hand in a real browser before a lead counts as Hot. The "Confirmed by Claude" column shows which ones were checked.

| Group | Meaning | What you do |
|---|---|---|
| **A: Hot** | At least one confirmed deal-breaker | Personal email + screenshot or Loom. Deep-checked leads are **red**: reach out to these first |
| **New business** | Opened recently, with a deal-breaker or conversion problem | Launch-package pitch: brand + website + Google profile + ads |
| **B: Warm** | A real conversion problem | Short email that opens with it |
| **C: Low** | Cosmetic issues only | Only if the niche is thin |
| **No website** | Phone or social media only | Call, or message on Facebook/Instagram |
| **Check by hand** | Site refused the automated visit | Open it yourself |
| **Skip** | Site is fine, a chain, or geo-blocked | Nothing |

---

**Deep check** (`python generate_leads.py --deep <run folder>`): opens up to 20 pages of each Hot lead on a
phone-sized browser and checks broken pages and links, broken images, buttons that lead nowhere, unfinished
text, sideways scrolling, missing contact forms, inconsistent phone numbers and © years, and stale blogs.
Results go in a "Deep check" tab with a full-page screenshot of every page, and the lead turns **red**.

**Re-check the tracker** (`python generate_leads.py --recheck-master`): re-tests every lead in the master tracker
with the current rules, keeps Hot / Warm / New business / No website, removes the rest and keeps your Status,
Date sent and Notes. The old file is backed up first as `leads-master_backup_<date>.xlsx`.

## 4. The master tracker: `D:\Claude\Cold Emailing\lead-engine\leads-master.xlsx`

One row per business, ever. Every run adds only new businesses.

| Column | You fill it? | Notes |
|---|---|---|
| Business, Website/profile, Group, Niche, City, Biggest problem, Opening line, Owner, Email, Phone | No | Filled in by the tool |
| **Status** | Yes | Dropdown: New → Sent → Replied → Won, or Dead |
| **Date found** | No | Full date, e.g. 14-Oct-2026 |
| **Date sent** | Yes | Type the date you emailed them |
| **Follow-up due** | No | Calculates itself: Date sent + 4 days |
| **Notes** | Yes | Anything |
| Run file | No | Which run spreadsheet it came from |

**Garbage sheet:** move any lead you reject to the Garbage sheet. Future runs skip those businesses and
re-checks keep the sheet as it is.

If Claude's review finds a site is actually fine, that row is set to Group "Skip" and Status "Dead" automatically.

**Close the master file in Excel before a run**, otherwise the tool can't save to it (it will tell you).

---

## 5. Rules before you send

1. **Click the exact button or link you quote.** Claude confirms the top 10, but anything else is unconfirmed.
2. **Run 1–2 cities at a time.** DuckDuckGo pauses heavy use; the tool stops cleanly and keeps what it found.
   If that happens, wait a few minutes or use `--no-search`.
3. **Pitch what a visitor experiences, not "you're losing leads".** No tool can see their sales numbers.
4. **Never send cold email from myskoop.com.** Use separate warmed-up sending domains (see the plan document).

---

## 6. Known limits

- **Geo-blocked sites:** some US sites refuse visitors from outside the US ("not available in your region").
  They show as Skip, because the business sees its own site normally, so it isn't a defect to pitch.
- **Free sources have gaps:** expect dozens of businesses per city, not hundreds. OpenStreetMap is strong in
  US and European cities and thinner elsewhere.
- **New-business detection is partial:** domain age and "now open" searches catch some. Official
  business-registration lists (country by country) would catch more, as an add-on.
- **English wording:** button detection looks for English words, so non-English sites get fewer findings.
- **"No website" leads from the map** can occasionally have a site the map doesn't know about. Google the
  name before you call.
- **Bot checks are never bypassed.** Those sites stay "Check by hand".

---

## 7. Files

Everything lives in one folder:

```
D:\Claude\Cold Emailing\lead-engine\
  leads-master.xlsx            your master tracker (created on your first run)
  LEAD-ENGINE-GUIDE.md         this guide
  Generate-Leads-Plan.docx     the plan this was built from
  generate_leads.py            the command (find → check → score → spreadsheets → master)
  sources.py                   search, map, social pages, chains, domain age
  audit.py                     page-code checks, owner, hiring, ad tracking, scoring
  render.py                    real-browser checks + screenshots
  niches.py                    business-type presets (add your own here)
  claude-command\SKILL.md      backup copy of the /generate-leads command
  cache\                       7-day cache of checked sites
  output\                      one folder per run
```

The live `/generate-leads` command must stay at `C:\Users\Musab\.claude\skills\generate-leads\SKILL.md`,
because Claude Code only loads commands from there. If you edit the command, copy it to both places.

**One-time setup** (already done on this PC):
`pip install requests beautifulsoup4 openpyxl playwright` then `python -m playwright install chromium`
