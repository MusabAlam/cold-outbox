"""Check whether an email address can receive mail, without sending anything.
Usage: python verify_email.py addr1 addr2 ...   (or a file with one address per line)"""
import sys, smtplib, random, string, socket, json, os
import dns.resolver

PROVIDERS = {"google": "Google Workspace/Gmail", "outlook": "Microsoft 365", "protection.outlook": "Microsoft 365",
             "secureserver": "GoDaddy", "pphosted": "Proofpoint", "mimecast": "Mimecast", "zoho": "Zoho",
             "titan": "Titan", "barracuda": "Barracuda", "yahoodns": "Yahoo", "icloud": "iCloud"}

def txt(name):
    try: return [b"".join(r.strings).decode(errors="ignore") for r in dns.resolver.resolve(name, "TXT", lifetime=8)]
    except Exception: return []

def check(addr):
    addr = addr.strip(); dom = addr.split("@")[-1].lower()
    out = {"email": addr, "mx": None, "provider": None, "spf": False, "dmarc": False, "mailbox": "unknown", "detail": ""}
    try:
        mx = sorted(dns.resolver.resolve(dom, "MX", lifetime=8), key=lambda r: r.preference)
        hosts = [str(r.exchange).rstrip(".") for r in mx if str(r.exchange) != "."]
    except Exception as e:
        hosts = []
    if not hosts:
        out.update(mailbox="NO MAIL SERVER", detail="domain has no MX record; mail will bounce"); return out
    out["mx"] = hosts[0]
    out["provider"] = next((v for k, v in PROVIDERS.items() if k in hosts[0].lower()), "other")
    out["spf"] = any(t.lower().startswith("v=spf1") for t in txt(dom))
    out["dmarc"] = any(t.lower().startswith("v=dmarc1") for t in txt("_dmarc." + dom))
    try:
        s = smtplib.SMTP(hosts[0], 25, timeout=15); s.ehlo("musabalam.com"); s.mail("contact@musabalam.com")
        code, msg = s.rcpt(addr)
        fake = "".join(random.choices(string.ascii_lowercase, k=14)) + "@" + dom
        fcode, _ = s.rcpt(fake); s.quit()
        if code in (250, 251):
            out["mailbox"] = "accepts any address (can't confirm)" if fcode in (250, 251) else "EXISTS"
        elif 500 <= code < 600:
            m = msg.decode(errors="ignore")
            if "5.7" in m[:12] or "blocked" in m.lower() or "spamhaus" in m.lower():
                out["mailbox"] = "unknown (server refused the check from this PC)"
            elif "full" in m.lower() or "quota" in m.lower():
                out["mailbox"] = "MAILBOX FULL"
            else:
                out["mailbox"] = "DOES NOT EXIST"
            out["detail"] = m[:120]
        else:
            out["mailbox"] = "unknown"; out["detail"] = f"{code} {msg.decode(errors='ignore')[:80]}"
    except Exception as e:
        out["detail"] = f"server didn't answer the check ({type(e).__name__})"
    return out

if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) == 1 and os.path.isfile(args[0]): args = open(args[0]).read().split()
    for a in args: print(json.dumps(check(a)))
