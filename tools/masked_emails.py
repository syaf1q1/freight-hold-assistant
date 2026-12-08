"""Print gateway-masked emails (rules only, no local model). Usage: masked_emails.py [N|file ...]"""
import email, email.policy, os, pathlib, random, sys
from dotenv import load_dotenv
load_dotenv(".env")
from fha.ingest.link import build
from fha.privacy.gateway import open_gateway
from fha.privacy.masked_view import read_telegram_contacts
E = pathlib.Path(os.environ["EXPORTS_DIR"])
ds = build(E)
gw = open_gateway(pathlib.Path("data"), os.environ["VAULT_KEY"], ds.parties,
                  [r for s in ds.shipments.values() for r in s.tracker],
                  read_telegram_contacts(pathlib.Path(os.environ["COMPANY_DIR"])))
files = sorted((E / "emails").glob("*.eml"))
args = sys.argv[1:]
if args and args[0] == "subjects":
    for f in files:
        m = email.message_from_bytes(f.read_bytes(), policy=email.policy.default)
        print(f.name, "|", gw.mask_text(str(m["Subject"]), use_local_model=False).text)
    sys.exit()
pick = [E / "emails" / a for a in args if a.endswith(".eml")] or random.Random(int(args[0]) if args else 1).sample(files, 6)
for f in pick:
    m = email.message_from_bytes(f.read_bytes(), policy=email.policy.default)
    raw = "\n".join(f"{k}: {m[k]}" for k in ("From", "To", "Date", "Subject")) + "\n\n" + m.get_content()
    print("=" * 20, f.name)
    print(gw.mask_text(raw, use_local_model=False).text)
