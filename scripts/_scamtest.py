import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import scanner, fetchers
from engine.fresher import scam_signals

print("scam_signals test:")
print(" ", scam_signals("Great internship. Pay a registration fee of 999 and share your bank details.", "Data Entry Intern"))
print(" ", scam_signals("Normal role. Build APIs in Python.", "Software Engineer Intern"))

SCAM = {"source": "remotive", "company": "QuickMoney Solutions", "title": "Work From Home Data Entry Intern",
        "location": "Remote", "url": "https://example.com/scam",
        "posted": "", "description": "Earn daily! Pay a registration fee of Rs 999 via UPI. No interview, guaranteed job.",
        "ats": "remotive", "board": "", "job_type": "internship"}
GOOD = {"source": "remotive", "company": "Acme Labs", "title": "Software Engineer Intern",
        "location": "Remote", "url": "https://example.com/good",
        "posted": "", "description": "Build backend services. Stipend provided.",
        "ats": "remotive", "board": "", "job_type": "internship"}

async def fake_remotive(client): return [SCAM, GOOD]
async def empty(client, *a, **k): return []

fetchers.fetch_remotive = fake_remotive
fetchers.fetch_arbeitnow = empty
fetchers.fetch_himalayas = empty

r = asyncio.run(scanner.run_scan({"sources": ["aggregators"], "verify_online": False,
                                  "show_unverified": True, "india_only": False},
                                 lambda m, p: None))
print("\nstats:", r["stats"])
print("hidden:", r["hidden"])
print("shown:", [(j["company"], j["title"], j["check"]) for j in r["jobs"]])
