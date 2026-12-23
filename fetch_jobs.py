#!/usr/bin/env python3
"""Pull internship postings from public job-board APIs and write docs/jobs.json.

Sources: Greenhouse, Lever, Ashby (public, no key needed) and USAJOBS (free key).
Standard library only, so it runs anywhere with Python 3.8+.

Usage:
  python scripts/fetch_jobs.py             # fetch and write docs/jobs.json
  python scripts/fetch_jobs.py --validate  # check which employer boards respond
  python scripts/fetch_jobs.py --demo      # write sample data to preview the site
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
OUT_PATH = ROOT / "docs" / "jobs.json"
UA = "internship-tracker/1.0 (personal job search)"

US_STATES = set(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT "
    "NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split()
)
FOREIGN_WORDS = (
    "canada", "united kingdom", "london", "india", "germany", "france", "ireland",
    "australia", "singapore", "brazil", "mexico", "japan", "toronto", "vancouver",
    "berlin", "paris", "dublin", "amsterdam", "netherlands", "spain", "israel",
    "emea", "apac", "europe", "poland", "philippines", "nigeria", "kenya",
)


def is_us(location: str) -> bool:
    """Best-effort US check. Empty or unrecognized locations are kept."""
    if not location:
        return True
    low = location.lower()
    if "united states" in low or "usa" in low or "u.s." in low:
        return True
    if any(code in US_STATES for code in re.findall(r",\s*([A-Z]{2})\b", location)):
        return True
    if any(w in low for w in FOREIGN_WORDS):
        return False
    return True


def http_json(url, headers=None, timeout=25, retries=2):
    h = {"User-Agent": UA, "Accept": "application/json"}
    h.update(headers or {})
    last = None
    for _ in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (400, 401, 403, 404):  # won't improve on retry
                break
        except Exception as e:  # network blips, timeouts, bad JSON
            last = e
    raise RuntimeError(str(last))


# ---------- source fetchers: each returns a list of raw postings ----------

def fetch_greenhouse(token):
    data = http_json(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs")
    out = []
    for j in data.get("jobs", []):
        out.append({
            "id": str(j.get("id")),
            "title": j.get("title", ""),
            "location": (j.get("location") or {}).get("name", ""),
            "url": j.get("absolute_url", ""),
            "posted": (j.get("updated_at") or "")[:10],
        })
    return out


def fetch_lever(token):
    data = http_json(f"https://api.lever.co/v0/postings/{token}?mode=json")
    out = []
    for j in data if isinstance(data, list) else []:
        created = j.get("createdAt")
        posted = ""
        if created:
            posted = datetime.fromtimestamp(created / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
        out.append({
            "id": str(j.get("id")),
            "title": j.get("text", ""),
            "location": (j.get("categories") or {}).get("location", "") or "",
            "url": j.get("hostedUrl", ""),
            "posted": posted,
        })
    return out


def fetch_ashby(token):
    data = http_json(f"https://api.ashbyhq.com/posting-api/job-board/{token}")
    out = []
    for j in data.get("jobs", []):
        out.append({
            "id": str(j.get("id")),
            "title": j.get("title", ""),
            "location": j.get("location", "") or "",
            "url": j.get("jobUrl", "") or j.get("applyUrl", ""),
            "posted": (j.get("publishedAt") or "")[:10],
        })
    return out


FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby}


def fetch_usajobs(cfg, key, email):
    """Federal postings aimed at students (Pathways internships etc.)."""
    seen, out = set(), []
    headers = {"Host": "data.usajobs.gov", "User-Agent": email, "Authorization-Key": key}
    for kw in cfg.get("keywords", ["intern"]):
        params = urllib.parse.urlencode(
            {"Keyword": kw, "HiringPath": "student", "ResultsPerPage": 500}
        )
        data = http_json(f"https://data.usajobs.gov/api/search?{params}", headers=headers)
        items = (data.get("SearchResult") or {}).get("SearchResultItems", [])
        for item in items:
            d = item.get("MatchedObjectDescriptor", {})
            pid = d.get("PositionID") or item.get("MatchedObjectId")
            if not pid or pid in seen:
                continue
            seen.add(pid)
            out.append({
                "id": str(pid),
                "title": d.get("PositionTitle", ""),
                "company": d.get("OrganizationName", "US Government"),
                "location": d.get("PositionLocationDisplay", ""),
                "url": d.get("PositionURI", ""),
                "posted": (d.get("PublicationStartDate") or "")[:10],
            })
    return out


# ---------- filtering and tagging ----------

class Matcher:
    def __init__(self, cfg):
        self.intern = re.compile(cfg["intern_regex"], re.I)
        self.exclude = re.compile(cfg["exclude_regex"], re.I) if cfg.get("exclude_regex") else None
        self.us_only = cfg.get("us_only", True)
        self.fields = {
            name: re.compile("|".join(re.escape(k) for k in kws), re.I)
            for name, kws in cfg["fields"].items()
        }

    def accept(self, title, location):
        if not self.intern.search(title):
            return False
        if self.exclude and self.exclude.search(title):
            return False
        if self.us_only and not is_us(location):
            return False
        return True

    def tags(self, title, default_tags):
        found = [n for n, rx in self.fields.items() if rx.search(title)]
        for t in default_tags:
            if t not in found:
                found.append(t)
        return found


def build_record(raw, company, source, tags, today, first_seen_map):
    jid = f"{source}:{company}:{raw['id']}"
    return {
        "id": jid,
        "company": company,
        "title": raw["title"].strip(),
        "location": raw["location"].strip() or "Location not listed",
        "url": raw["url"],
        "source": source,
        "tags": tags,
        "posted": raw.get("posted", ""),
        "first_seen": first_seen_map.get(jid, today),
    }


# ---------- main flow ----------

def load_previous():
    try:
        return json.loads(OUT_PATH.read_text())
    except Exception:
        return {"jobs": []}


def run_fetch(cfg):
    matcher = Matcher(cfg)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    previous = load_previous()
    first_seen = {j["id"]: j.get("first_seen", today) for j in previous.get("jobs", [])}
    prev_by_company = {}
    for j in previous.get("jobs", []):
        prev_by_company.setdefault(j["company"], []).append(j)

    errors, jobs, ok_sources = [], [], 0

    def work(c):
        return c, FETCHERS[c["source"]](c["token"])

    companies = [c for c in cfg["companies"] if c["source"] in FETCHERS]
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [(c, pool.submit(work, c)) for c in companies]
        for c, fut in futures:
            try:
                _, postings = fut.result()
                ok_sources += 1
            except Exception as e:
                errors.append({"source": c["name"], "error": str(e)[:200]})
                # keep last known listings so a blip doesn't wipe them out
                jobs.extend(prev_by_company.get(c["name"], []))
                continue
            for raw in postings:
                if matcher.accept(raw["title"], raw["location"]):
                    tags = matcher.tags(raw["title"], c.get("tags", []))
                    jobs.append(build_record(raw, c["name"], c["source"], tags, today, first_seen))

    usa = cfg.get("usajobs", {})
    key, email = os.environ.get("USAJOBS_API_KEY"), os.environ.get("USAJOBS_EMAIL")
    usajobs_status = "disabled"
    if usa.get("enabled", True):
        if key and email:
            try:
                for raw in fetch_usajobs(usa, key, email):
                    if matcher.accept(raw["title"], raw["location"]):
                        tags = matcher.tags(raw["title"], usa.get("default_tags", ["Government"]))
                        jobs.append(build_record(raw, raw["company"], "usajobs", tags, today, first_seen))
                ok_sources += 1
                usajobs_status = "ok"
            except Exception as e:
                errors.append({"source": "USAJOBS", "error": str(e)[:200]})
                jobs.extend(j for j in previous.get("jobs", []) if j["source"] == "usajobs")
                usajobs_status = "error"
        else:
            usajobs_status = "skipped (set USAJOBS_API_KEY and USAJOBS_EMAIL)"

    if ok_sources == 0:
        print("No source responded; leaving the existing jobs.json untouched.", file=sys.stderr)
        for e in errors[:5]:
            print(f"  {e['source']}: {e['error']}", file=sys.stderr)
        return 1

    # de-duplicate, newest first
    uniq = {j["id"]: j for j in jobs}
    jobs = sorted(uniq.values(), key=lambda j: (j["first_seen"], j["posted"]), reverse=True)
    write_output(cfg, jobs, errors, {"employers_ok": ok_sources, "usajobs": usajobs_status})
    print(f"Wrote {len(jobs)} internships; {len(errors)} source(s) had errors.")
    for e in errors:
        print(f"  ! {e['source']}: {e['error']}")
    return 0


def write_output(cfg, jobs, errors, stats):
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "fields": list(cfg["fields"].keys()),
        "count": len(jobs),
        "stats": stats,
        "errors": errors,
        "jobs": jobs,
    }
    OUT_PATH.write_text(json.dumps(payload, indent=1))


def run_validate(cfg):
    bad = 0
    for c in cfg["companies"]:
        fn = FETCHERS.get(c["source"])
        if not fn:
            print(f"SKIP  {c['name']}: unknown source {c['source']}")
            continue
        try:
            n = len(fn(c["token"]))
            print(f"OK    {c['name']:<28} {n} postings total")
        except Exception as e:
            bad += 1
            print(f"FAIL  {c['name']:<28} {c['source']}/{c['token']}: {str(e)[:80]}")
    print(f"\n{bad} board(s) failed. Remove or fix those entries in config.json.")
    return 0


def run_demo(cfg):
    today = datetime.now(timezone.utc)
    d = lambda n: (today - timedelta(days=n)).strftime("%Y-%m-%d")
    sample = [
        ("Example Legal Aid Society", "Legal Intern, Summer 2027", "New York, NY", ["Legal", "Criminal Justice"], 1),
        ("Example Newsroom", "Investigative Reporting Intern", "Washington, DC", ["Journalism", "Investigation"], 2),
        ("Example Policy Institute", "Research Intern", "Remote, US", ["Research", "Advocacy"], 4),
        ("Example Consulting Co.", "Social Impact Consulting Intern", "Chicago, IL", ["Consulting", "Social Impact"], 9),
        ("Example Federal Agency", "Student Trainee (Forensic Science)", "Quantico, VA", ["Government", "Forensic"], 15),
    ]
    jobs = [
        {
            "id": f"demo:{i}", "company": c, "title": t, "location": loc, "url": "https://example.com",
            "source": "demo", "tags": tags, "posted": d(age), "first_seen": d(age),
        }
        for i, (c, t, loc, tags, age) in enumerate(sample)
    ]
    write_output(cfg, jobs, [], {"employers_ok": 0, "usajobs": "demo"})
    print(f"Wrote {len(jobs)} DEMO listings to {OUT_PATH}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--demo", action="store_true")
    args = ap.parse_args()
    cfg = json.loads(CONFIG_PATH.read_text())
    if args.validate:
        return run_validate(cfg)
    if args.demo:
        return run_demo(cfg)
    return run_fetch(cfg)


if __name__ == "__main__":
    sys.exit(main())
