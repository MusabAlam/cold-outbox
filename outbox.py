"""Cold outbox: sends approved outreach emails through Titan (GoDaddy) on a schedule.

Runs every 15 minutes on GitHub Actions (see .github/workflows/outbox.yml). Each run:
  1. Reads new inbox mail: phone approvals, lead replies, opt-outs, bounces.
  2. Emails an approval digest for any batch that is waiting for approval.
  3. Sends due emails from approved batches (spaced out, capped per day).
  4. Queues the closing follow-up for leads who never replied.
  5. Emails a daily summary.
State lives in state/*.json and is committed back to the repo by the workflow.

Local use:
  python outbox.py --dry-run      render everything due into preview/ without sending
  python outbox.py --status       print queue status
Needs env var TITAN_PASSWORD (GitHub secret) for real runs.
"""
import argparse, datetime as dt, email, email.utils, html, imaplib, json, os, random, re, smtplib, ssl, string, sys, time
from email.header import decode_header, make_header
from email.message import EmailMessage
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
QUEUE = ROOT / "queue"
STATE = ROOT / "state"
NOW = dt.datetime.now(dt.timezone.utc)
LOG = []


def log(msg):
    line = f"[{NOW:%Y-%m-%d %H:%M}Z] {msg}"
    LOG.append(line)
    print(line)


# ---------- state ----------
def load(name, default):
    p = STATE / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def save(name, data):
    STATE.mkdir(exist_ok=True)
    (STATE / name).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def batches():
    out = []
    for p in sorted(QUEUE.glob("*.json")):
        out.append((p, json.loads(p.read_text(encoding="utf-8"))))
    return out


def save_batch(p, b):
    p.write_text(json.dumps(b, indent=1, ensure_ascii=False), encoding="utf-8")


def parse_time(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def domain(addr):
    return addr.split("@")[-1].lower().strip()


FREE_MAIL = {"gmail.com", "googlemail.com", "yahoo.com", "hotmail.com", "outlook.com", "live.com", "icloud.com",
             "me.com", "aol.com", "msn.com", "proton.me", "protonmail.com", "alaska.net"}


# ---------- connections ----------
def imap():
    c = imaplib.IMAP4_SSL(CFG["imap_host"], CFG["imap_port"], ssl_context=ssl.create_default_context())
    c.login(CFG["from_address"], os.environ["TITAN_PASSWORD"])
    return c


def smtp():
    s = smtplib.SMTP_SSL(CFG["smtp_host"], CFG["smtp_port"], context=ssl.create_default_context(), timeout=60)
    s.login(CFG["from_address"], os.environ["TITAN_PASSWORD"])
    return s


def hdr(v):
    try:
        return str(make_header(decode_header(v or "")))
    except Exception:
        return v or ""


def body_text(msg):
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(part.get("Content-Disposition")):
                return part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                raw = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
                return re.sub(r"<[^>]+>", " ", raw)
        return ""
    return (msg.get_payload(decode=True) or b"").decode(msg.get_content_charset() or "utf-8", "replace")


def first_lines(text, n=4):
    keep = []
    for line in text.splitlines():
        if line.startswith(">") or re.match(r"^On .+wrote:$", line.strip()):
            break
        if line.strip():
            keep.append(line.strip())
        if len(keep) >= n:
            break
    return " / ".join(keep)


# ---------- rendering ----------
def signature_line(region):
    if region == "me":
        return f"Web &amp; UX Designer<br>WhatsApp: {CFG['whatsapp']} &middot; {CFG['website']}"
    return f"Web &amp; UX Designer<br>{CFG['website']} &middot; {CFG['linkedin']}"


def signature_text(region):
    if region == "me":
        return f"Musab Alam\nWeb & UX Designer\nWhatsApp: {CFG['whatsapp']}\n{CFG['website']}"
    return f"Musab Alam\nWeb & UX Designer\n{CFG['website']}\n{CFG['linkedin']}"


def render(item):
    body = item["body_text"].strip()
    if not body.startswith("Hi "):  # safety net: never send an email without a greeting
        name = item.get("greeting") or (item.get("business", "").strip() + " team")
        body = "Hi " + name + ",\n\n" + body
    region = item.get("region", "us")
    footer = f'{CFG["address"]}. Not useful? Reply "no thanks" and I won\'t write again.'
    plain = f"{body}\n\n{signature_text(region)}\n\n{footer}\n"
    paras = "".join(
        f'<p style="margin:0 0 16px;">{html.escape(p).replace(chr(10), "<br>")}</p>' for p in body.split("\n\n")
    )
    tpl = (ROOT / "templates" / f"{item.get('template', 'letter')}.html").read_text(encoding="utf-8")
    page = (tpl.replace("{{BODY_HTML}}", paras).replace("{{AVATAR}}", "cid:avatar@musabalam.com")
               .replace("{{SIGNATURE_LINE}}", signature_line(region)).replace("{{ADDRESS}}", html.escape(CFG["address"]))
               .replace("{{SUBJECT}}", html.escape(item["subject"])))
    return plain, page


def build(item, in_reply_to=None):
    plain, page = render(item)
    m = EmailMessage()
    m["From"] = email.utils.formataddr((CFG["from_name"], CFG["from_address"]))
    m["To"] = item["to"]
    m["Subject"] = item["subject"]
    m["Date"] = email.utils.formatdate(localtime=False)
    m["Message-ID"] = email.utils.make_msgid(domain=domain(CFG["from_address"]))
    if in_reply_to:
        m["In-Reply-To"] = in_reply_to
        m["References"] = in_reply_to
    m.set_content(plain)
    m.add_alternative(page, subtype="html")
    # photo travels inside the email (no public hosting needed)
    html_part = m.get_payload()[1]
    html_part.add_related((ROOT / "templates" / "musab-avatar.jpg").read_bytes(), "image", "jpeg",
                          cid="<avatar@musabalam.com>", disposition="inline", filename="musab.jpg")
    return m


def find_original(conn, to_addr, subject):
    """Message-ID of the latest email we sent to this address with this subject (for threading)."""
    try:
        conn.select(f'"{CFG["sent_folder"]}"', readonly=True)
        typ, data = conn.uid("SEARCH", None, "TO", f'"{to_addr}"')
        uids = data[0].split() if data and data[0] else []
        for uid in reversed(uids):
            typ, d = conn.uid("FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID SUBJECT)])")
            h = email.message_from_bytes(d[0][1])
            if hdr(h["Subject"]).strip().lower() == subject.strip().lower():
                return h["Message-ID"]
    except Exception as e:
        log(f"thread lookup failed for {to_addr}: {e}")
    return None


def send_mail(s, conn, msg, save_copy=True):
    s.send_message(msg)
    if save_copy and conn is not None:
        try:
            conn.append(f'"{CFG["sent_folder"]}"', r"(\Seen)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        except Exception as e:
            log(f"could not save copy to Sent: {e}")


def system_mail(s, conn, subject, text):
    m = EmailMessage()
    m["From"] = email.utils.formataddr(("Outbox", CFG["from_address"]))
    m["To"] = CFG["notify_to"]
    m["Subject"] = subject
    m["Message-ID"] = email.utils.make_msgid(domain=domain(CFG["from_address"]))
    m.set_content(text)
    s.send_message(m)


# ---------- inbox processing ----------
def process_inbox(conn, s, all_batches, sup, inbox_state, events):
    conn.select("INBOX", readonly=True)
    last = inbox_state.get("last_uid", 0)
    typ, data = conn.uid("SEARCH", None, f"UID {last + 1}:*")
    uids = [int(u) for u in (data[0].split() if data and data[0] else []) if int(u) > last]
    lead_addrs = {}
    for p, b in all_batches:
        for it in b["items"]:
            lead_addrs[it["to"].lower()] = (b, it)
    lead_domains = {domain(a) for a in lead_addrs} - FREE_MAIL
    approver = CFG["approver"].lower()
    for uid in uids:
        typ, d = conn.uid("FETCH", str(uid), "(BODY.PEEK[])")
        msg = email.message_from_bytes(d[0][1])
        frm = email.utils.parseaddr(msg.get("From", ""))[1].lower()
        subj = re.sub(r"\s+", " ", hdr(msg.get("Subject")))  # long subjects arrive folded across lines
        text = body_text(msg)
        auto = (msg.get("Auto-Submitted", "no").lower() != "no") or bool(re.search(r"out of (the )?office|automatic reply|auto.?reply", subj, re.I))
        # 1) approvals from the phone
        if frm == approver:
            m = re.search(r"\[(?:code|Code) ([A-Z0-9]{5})\]", subj)
            word = first_lines(text, 1).strip().lower()
            if m:
                code = m.group(1)
                for p, b in all_batches:
                    if b.get("approval_code") == code and b.get("approval") == "pending":
                        if re.match(r"^(ok|okay|yes|approve|approved|send|go)\b", word):
                            b["approval"] = "approved"; b["approved_at"] = NOW.isoformat()
                            drop = []
                            ex = re.search(r"except\s+([\d ,&and]+)", word)
                            if ex:
                                drop = sorted({int(n) for n in re.findall(r"\d+", ex.group(1))})
                                for n in drop:
                                    if 1 <= n <= len(b["items"]):
                                        b["items"][n - 1]["status"] = "dropped"
                            note = f", dropped #{', #'.join(map(str, drop))}" if drop else ""
                            events.append(f"Batch {b['batch_id']} approved from phone{note}.")
                        elif re.match(r"^(no|cancel|stop|hold)\b", word):
                            b["approval"] = "cancelled"
                            events.append(f"Batch {b['batch_id']} cancelled from phone.")
                        save_batch(p, b)
            inbox_state["last_uid"] = uid
            continue
        # 2) bounces
        if re.search(r"mailer-daemon|postmaster", frm) or re.search(r"delivery (status|failure)|undeliver|returned mail", subj, re.I):
            failed = set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)) & set(lead_addrs)
            for a in failed:
                b, it = lead_addrs[a]
                it["status"] = "bounced"; sup.add(a)
                events.append(f"BOUNCE: {a} ({it.get('business','')})")
            inbox_state["last_uid"] = uid
            continue
        # 3) replies from leads (address or same domain)
        if frm in lead_addrs or domain(frm) in lead_domains:
            match = lead_addrs.get(frm)
            biz = match[1].get("business", frm) if match else frm
            snippet = first_lines(text, 4)[:400]
            if auto:
                events.append(f"Auto-reply from {biz} <{frm}>: {snippet[:150]}")
            else:
                sup.add(frm)
                if domain(frm) not in FREE_MAIL:
                    sup.add("@" + domain(frm))
                optout = any(w in text.lower()[:600] for w in CFG["opt_out_words"])
                kind = "OPT-OUT" if optout else "REPLY"
                events.append(f"{kind} from {biz} <{frm}>: {snippet}")
                if s is not None:
                    system_mail(s, None, f"[Outbox] {kind}: {biz} replied",
                                f"{biz} <{frm}> replied to: {subj}\n\n{snippet}\n\nAll emails to them are stopped. Open contact@musabalam.com to answer.")
        inbox_state["last_uid"] = uid


# ---------- approvals ----------
def send_digests(s, all_batches, events):
    for p, b in all_batches:
        if b.get("approval") != "pending" or b.get("digest_sent"):
            continue
        if not b.get("approval_code"):
            b["approval_code"] = "".join(random.choices(string.ascii_uppercase + string.digits, k=5))
        lines = [f"Batch: {b['batch_id']}  ({len(b['items'])} emails)", ""]
        for i, it in enumerate(b["items"], 1):
            when = parse_time(it["send_at"]).strftime("%a %d %b %H:%M UTC")
            lines += [f"{i}. {it.get('business','')} <{it['to']}>  {when}", f"   Subject: {it['subject']}"]
            lines += ["   " + l for l in it["body_text"].strip().splitlines() if l.strip()][:8]
            lines.append("")
        lines += ["Reply OK to send all of these on schedule.", "Reply OK except 3, 7 to send all but those numbers.",
                  "Reply CANCEL to drop the batch.", "",
                  "Nothing goes out until you reply OK."]
        system_mail(s, None, f"[Outbox] Approve {len(b['items'])} emails: {b['batch_id']} [code {b['approval_code']}]", "\n".join(lines))
        b["digest_sent"] = NOW.isoformat()
        save_batch(p, b)
        events.append(f"Approval request sent for {b['batch_id']}.")


# ---------- sending ----------
def sent_today(sent_log):
    day = NOW.date().isoformat()
    return sum(1 for r in sent_log if r["at"].startswith(day) and r.get("status") == "sent")


def recent_bounces(sent_log, all_batches):
    # bounces before bounces_reset_at (set when Musab clears a pause) no longer count
    reset = CFG.get("bounces_reset_at", "")
    last = [r["to"] for r in sent_log[-50:] if r["at"] > reset]
    bounced = {it["to"].lower() for _, b in all_batches for it in b["items"] if it.get("status") == "bounced"}
    return sum(1 for a in last if a.lower() in bounced)


def suppressed(addr, sup):
    a = addr.lower()
    return a in sup or ("@" + domain(a)) in sup


def send_due(s, conn, all_batches, sup, sent_log, events, dry):
    if recent_bounces(sent_log, all_batches) >= CFG["pause_if_bounces_in_last_50"]:
        events.append("PAUSED: too many recent bounces. Fix the list, then clear state/paused.json.")
        save("paused.json", {"since": NOW.isoformat()})
        return
    if (STATE / "paused.json").exists():
        events.append("Sending is paused (state/paused.json).")
        return
    budget = min(CFG["max_per_run"], CFG["daily_cap"] - sent_today(sent_log))
    for p, b in all_batches:
        if b.get("approval") != "approved":
            continue
        for it in b["items"]:
            if budget <= 0:
                return
            if it.get("status", "queued") != "queued" or parse_time(it["send_at"]) > NOW:
                continue
            if suppressed(it["to"], sup):
                it["status"] = "skipped_suppressed"; save_batch(p, b); continue
            reply_to = find_original(conn, it["to"], it["thread_subject"]) if (it.get("thread_subject") and conn) else None
            msg = build(it, reply_to)
            if dry:
                out = ROOT / "preview"; out.mkdir(exist_ok=True)
                (out / f"{it['id']}.eml").write_bytes(msg.as_bytes())
                log(f"DRY: would send {it['to']} | {it['subject']}")
                budget -= 1
                continue
            try:
                send_mail(s, conn, msg)
                it["status"] = "sent"; it["sent_at"] = NOW.isoformat(); it["message_id"] = msg["Message-ID"]
                sent_log.append({"at": dt.datetime.now(dt.timezone.utc).isoformat(), "to": it["to"], "subject": it["subject"], "batch": b["batch_id"], "status": "sent"})
                events.append(f"SENT: {it.get('business','')} <{it['to']}> {it['subject']}")
                budget -= 1
                save_batch(p, b)
                time.sleep(CFG["gap_seconds"] + random.randint(0, 10))
            except Exception as e:
                it["status"] = "error"; it["error"] = str(e)[:200]
                events.append(f"ERROR sending to {it['to']}: {e}")
                save_batch(p, b)


# ---------- automatic closing follow-up ----------
def queue_closers(all_batches, sup, events):
    """For first emails/follow-up #1 that got no reply, queue a polite closing note (still needs phone approval)."""
    pending = []
    for p, b in all_batches:
        for it in b["items"]:
            if it.get("status") != "sent" or it.get("closer_queued") or it.get("kind") == "closer":
                continue
            if it.get("kind") not in ("followup1",):
                continue
            if suppressed(it["to"], sup):
                continue
            sent_at = parse_time(it["sent_at"])
            if NOW - sent_at < dt.timedelta(days=CFG["followup_close_days"] - 1):
                continue
            name = it.get("greeting", "there")
            when = NOW + dt.timedelta(days=1)
            when = when.replace(hour=it.get("local_send_hour_utc", 15), minute=random.randint(0, 50), second=0, microsecond=0)
            pending.append({
                "id": it["id"] + "-close", "business": it.get("business", ""), "to": it["to"], "region": it.get("region", "us"),
                "kind": "closer", "greeting": name, "thread_subject": it.get("thread_subject") or it["subject"].removeprefix("Re: ").strip(),
                "subject": it["subject"] if it["subject"].startswith("Re:") else "Re: " + it["subject"],
                "body_text": f"Hi {name},\n\nI'll stop here so I'm not filling your inbox. If you ever want the list of fixes, just reply \"send it\" and I'll share it.\n\nWishing you a great season.",
                "send_at": when.isoformat(), "local_send_hour_utc": it.get("local_send_hour_utc", 15), "status": "queued",
            })
            it["closer_queued"] = True
            save_batch(p, b)
    if pending:
        bid = f"{NOW:%Y-%m-%d}-closers"
        path = QUEUE / f"{bid}.json"
        if path.exists():
            existing = json.loads(path.read_text(encoding="utf-8"))
            existing["items"] += pending
            save_batch(path, existing)
        else:
            save_batch(path, {"batch_id": bid, "approval": "pending", "created": NOW.isoformat(), "items": pending})
        events.append(f"Queued {len(pending)} closing follow-ups for approval.")


# ---------- daily summary ----------
def daily_summary(s, all_batches, sent_log, events, st):
    today = NOW.date().isoformat()
    if NOW.hour < CFG["summary_hour_utc"] or st.get("last_summary") == today:
        return
    items = [it for _, b in all_batches for it in b["items"]]
    upcoming = [it for _, b in all_batches if b.get("approval") == "approved" for it in b["items"]
                if it.get("status", "queued") == "queued" and parse_time(it["send_at"]) < NOW + dt.timedelta(hours=24)]
    waiting = [b["batch_id"] for _, b in all_batches if b.get("approval") == "pending"]
    hist = load("history.json", [])
    lines = [f"Outbox summary for {today}", "",
             f"Sent today: {sent_today(sent_log)}",
             f"Sent all time: {sum(1 for r in sent_log if r.get('status') == 'sent')}",
             f"Bounced all time: {sum(1 for it in items if it.get('status') == 'bounced')}",
             f"Sending in next 24h: {len(upcoming)}",
             f"Waiting for your OK: {', '.join(waiting) or 'nothing'}", "",
             "Today's events:"] + [f"- {e}" for e in hist if e.startswith(f"[{today}")][-40:]
    system_mail(s, None, f"[Outbox] Daily summary {today}", "\n".join(lines))
    st["last_summary"] = today


def status():
    for p, b in batches():
        counts = {}
        for it in b["items"]:
            counts[it.get("status", "queued")] = counts.get(it.get("status", "queued"), 0) + 1
        print(f"{b['batch_id']:40} approval={b.get('approval'):10} {counts}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()
    if a.status:
        return status()
    sup = set(load("suppression.json", []))
    sent_log = load("sent_log.json", [])
    inbox_state = load("inbox.json", {})
    st = load("run_state.json", {})
    events = []
    all_batches = batches()
    if not a.dry_run and not os.environ.get("TITAN_PASSWORD"):
        print("TITAN_PASSWORD secret is not set yet; nothing to do.")
        return
    if a.dry_run:
        for p, b in all_batches:
            b["approval"] = "approved" if b.get("approval") == "pending" else b.get("approval")
        send_due(None, None, all_batches, sup, sent_log, events, dry=True)
        print("\n".join(events)); return
    conn = imap()
    s = smtp()
    try:
        if not inbox_state.get("last_uid"):
            # first run: start from the newest message, don't re-process old mail
            conn.select("INBOX", readonly=True)
            typ, data = conn.uid("SEARCH", None, "ALL")
            u = data[0].split() if data and data[0] else []
            inbox_state["last_uid"] = int(u[-1]) if u else 0
        process_inbox(conn, s, all_batches, sup, inbox_state, events)
        for p, b in all_batches:
            save_batch(p, b)
        send_digests(s, all_batches, events)
        send_due(s, conn, all_batches, sup, sent_log, events, dry=False)
        queue_closers(batches(), sup, events)
        hist = load("history.json", [])
        hist += [f"[{NOW:%Y-%m-%d %H:%M}Z] {e}" for e in events]
        save("history.json", hist[-2000:])
        daily_summary(s, batches(), sent_log, events, st)
    finally:
        save("suppression.json", sorted(sup))
        save("sent_log.json", sent_log)
        save("inbox.json", inbox_state)
        save("run_state.json", st)
        try: s.quit()
        except Exception: pass
        try: conn.logout()
        except Exception: pass
    for e in events:
        log(e)


if __name__ == "__main__":
    main()
