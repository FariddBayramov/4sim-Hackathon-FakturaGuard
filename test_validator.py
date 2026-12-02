import json, glob
from validator import check_invoice

catalog = json.load(open("data/catalog.json", encoding="utf-8"))
seen, good = {}, 0
files = sorted(glob.glob("data/truth/*.json"))
for f in files:
    inv = json.load(open(f, encoding="utf-8"))
    status, found = check_invoice(inv, catalog, seen)
    exp = {e["type"] for e in inv["errors"]}
    got = {x["code"] for x in found}
    # e-qaimədə 'vat'/'line_total' kimi kodlar eynidir; 'line_sum' və 'total_*' əlavə yan təsirlər ola bilər
    hit = exp <= got and (bool(exp) == (status != "green"))
    good += hit
    print(inv["id"], status.upper().ljust(6), "gözlənən:", sorted(exp), "tapılan:", sorted(got), "OK" if hit else "FƏRQ")
print(f"{good}/{len(files)} düz")
