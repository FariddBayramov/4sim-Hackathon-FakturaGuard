import json, sys, glob
from ocr_eqaime import read_eqaime, to_num

total = ok = 0
for f in sorted(glob.glob("data/truth/*.json")):
    inv = json.load(open(f, encoding="utf-8"))
    if inv["template"] != "eqaime":
        continue
    try:
        res = read_eqaime("data/" + inv["image"])
    except Exception as e:
        print(inv["id"], "XƏTA:", e); continue
    data_rows = res["rows"][:-1]
    t = o = 0
    for ln, row in zip(inv["lines"], data_rows):
        for col, key in ((3, "qty"), (4, "price"), (5, "c6"), (8, "c9"), (12, "c13"), (13, "c14")):
            t += 1
            v = to_num(row[col]["text"])
            if v is None and key == "c13":
                v = 0.0                    # ƏDV-dən azad sətirdə 13-cü xana boş qalır = 0
            o += (v is not None and abs(v - ln[key]) < 0.005)
    print(f"{inv['id']}  sətir {len(inv['lines'])}/{len(data_rows)}  rəqəm xanaları düz: {o}/{t}")
    total += t; ok += o
print("CƏMİ:", ok, "/", total)
