"""Masked profile of exports/emails: header names, shapes, counts. Prints no raw personal data."""
import collections, email, email.policy, os, pathlib, re, sys
from dotenv import load_dotenv
load_dotenv(".env")
E = pathlib.Path(os.environ["EXPORTS_DIR"]) / "emails"
shape = lambda t: re.sub(r"[a-z]+", "a", re.sub(r"[A-Z]+", "A", re.sub(r"\d+", "9", t)))
FREE = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "live.com", "ymail.com", "icloud.com"}
hdr, ctype, cs, dom, dates, multipart, att = (collections.Counter() for _ in range(7))
for f in sorted(E.glob("*.eml")):
    m = email.message_from_bytes(f.read_bytes(), policy=email.policy.default)
    for k in m.keys():
        hdr[k] += 1
    ctype[m.get_content_type()] += 1
    multipart[m.is_multipart()] += 1
    for part in m.walk():
        cs[str(part.get_content_charset())] += 1
        if part.get_filename():
            att[shape(part.get_filename())] += 1
    for k in ("From", "To", "Cc"):
        for a in re.findall(r"@([\w.-]+)", str(m.get(k, ""))):
            dom[(k, "FREEMAIL" if a.lower() in FREE else a.lower())] += 1
    dates[shape(str(m.get("Date", "")))] += 1
print("files", len(list(E.glob("*.eml"))))
for name, c in [("headers", hdr), ("content types", ctype), ("charsets", cs), ("multipart", multipart),
                ("attachments (shape)", att), ("date shapes", dates)]:
    print(f"\n{name}:", c.most_common(25))
print("\nmail domains:")
for (k, d), n in sorted(dom.items(), key=lambda x: -x[1])[:60]:
    print(f"  {k:4} {d:40} {n}")
