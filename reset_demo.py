# -*- coding: utf-8 -*-
"""
reset_demo.py - demodan əvvəl agentin yaratdığı hər şeyi silir (data/ toxunulmur):
work/, output/, reports/, drafts/, archive/, memory/ledger.json, memory/lifecycle.json; memory/notes.md boş şablona qayıdır.
İşə sal:  py reset_demo.py
"""
import os
import shutil

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
for d in ("work", "output", "reports", "drafts", "archive"):
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d, exist_ok=True)
    print("təmizləndi:", d + "/")
for f in ("ledger.json", "lifecycle.json", "sent.json"):
    if os.path.exists(os.path.join("memory", f)):
        os.remove(os.path.join("memory", f))
        print("silindi: memory/" + f)
os.makedirs("memory", exist_ok=True)
with open(os.path.join("memory", "notes.md"), "w", encoding="utf-8") as f:
    f.write("# FakturaGuard Yaddaş\n## Üstünlüklər\n## Təchizatçılar\n## Öyrəndiklərim\n## Emal jurnalı\n")
print("memory/notes.md boş şablona qaytarıldı. Demo hazırdır.")
