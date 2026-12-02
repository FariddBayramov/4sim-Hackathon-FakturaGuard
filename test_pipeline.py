import glob, json, sys
from pipeline import process_eqaime

ONLY = set(sys.argv[1:
])               # istəsən yalnız bəzi fakturaları işlət: python test_pipeline.py inv_01 inv_13
seen, rows = {}, []
for f in sorted(glob.glob("data/truth/*.json")):
    inv = json.load(open(f, encoding="utf-8"))
    if inv["template"] != "eqaime" or (ONLY and inv["id"] not in ONLY):
        continue
    out = process_eqaime("data/" + inv["image"], seen)
    exp = {e["type"] for e in inv["errors"]}
    got = {x["code"] for x in out["findings"] if x["code"] != "unknown_item"}
    reds = {x["code"] for x in out["findings"] if x["sev"] == "red"}
    caught = exp <= got
    false_alarm = (not exp) and bool(reds)
    print(f"{inv['id']}  {out['status'].upper():6} gözlənən={sorted(exp)} tapılan={sorted(got)}  "
          f"{'tutuldu' if exp and caught else 'səhv yox' if not exp else 'QAÇDI'}"
          f"{'  YALAN-SIQNAL' if false_alarm else ''}")
    rows.append((exp, caught, false_alarm))
errs = [r for r in rows if r[0]]
print(f"Səhvli fakturalar tutuldu: {sum(r[1] for r in errs)}/{len(errs)}")
print(f"Təmiz fakturalarda yalan siqnal: {sum(r[2] for r in rows)}/{sum(1 for r in rows if not r[0])}")
