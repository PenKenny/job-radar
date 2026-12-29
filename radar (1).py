"""Design job radar: fetches design jobs open to Nigerians and sends them to Telegram."""
import html, json, os, re, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

# ---------- EDIT THESE ----------
# Copy the RSS links from https://www.myjobmag.com/feeds/ (tap "Copy")
NIGERIA_FEEDS = [
    "https://www.myjobmag.com/jobsxml_by_categories.xml",
    "https://www.hotnigerianjobs.com/feed/rss.xml",
    "https://www.jobgurus.com.ng/jobs/feed",
    "https://www.ogajob.com.ng/feed/",      # trial
    "https://jobs.delon.ng/feed/",          # trial
]
# Company slug = the last part of its careers page link,
# e.g. jobs.lever.co/SLUG, job-boards.greenhouse.io/SLUG, jobs.ashbyhq.com/SLUG
GREENHOUSE, LEVER, ASHBY = [], [], []
# --------------------------------

TITLE = re.compile(r"\b(ui|ux|product designer|product design|web designer|web design|interaction designer)\b", re.I)
NIGERIA = re.compile(r"\b(nigeria|abuja|fct|abia|adamawa|akwa ibom|anambra|bauchi|bayelsa|benue|borno|cross river|delta state|ebonyi|edo|ekiti|enugu|gombe|imo|jigawa|kaduna|kano|katsina|kebbi|kogi|kwara|lagos|nasarawa|nassarawa|niger state|ogun|ondo|osun|oyo|plateau state|rivers state|sokoto|taraba|yobe|zamfara|ibadan|port harcourt|benin city|ikeja|lekki|abeokuta|akure|ilorin|jos|owerri|uyo|calabar|asaba|warri|onitsha|awka|aba|minna|maiduguri|yola|lokoja|makurdi|osogbo)\b", re.I)
OPEN = re.compile(r"\b(worldwide|anywhere|global|africa|emea)\b", re.I)

# Developer and engineer roles are skipped unless the title also says "design"
CODING = re.compile(r"\b(developer|engineer)\b", re.I)

# Titles above entry/mid level are skipped
SENIOR = re.compile(r"\b(senior|sr|lead|principal|staff|head|director|manager|vp)\b", re.I)

def wanted(title):
    return not SENIOR.search(title) and bool(TITLE.search(title)) and not (CODING.search(title) and "design" not in title.lower())

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "design-job-radar (personal use)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()

def get_json(url):
    return json.loads(get(url))

def job(title, company, location, link):
    return {"title": title or "", "company": company or "", "location": location or "", "link": link or ""}

def nigerian_feed(url):
    for item in ET.fromstring(get(url)).iter("item"):
        title = item.findtext("title") or ""
        for _ in range(3):
            title = html.unescape(title)
        yield job(title, "", "Nigeria", item.findtext("link"))

def remotive(_):
    for j in get_json("https://remotive.com/api/remote-jobs?category=design")["jobs"]:
        yield job(j["title"], j["company_name"], j.get("candidate_required_location"), j["url"])

def remoteok(_):
    for j in get_json("https://remoteok.com/api"):
        if "position" in j:
            yield job(j["position"], j.get("company"), j.get("location"), j.get("url"))

def weworkremotely(_):
    url = "https://weworkremotely.com/categories/remote-design-jobs.rss"
    for item in ET.fromstring(get(url)).iter("item"):
        yield job(item.findtext("title"), "", item.findtext("region"), item.findtext("link"))

def greenhouse(s):
    for j in get_json(f"https://boards-api.greenhouse.io/v1/boards/{s}/jobs")["jobs"]:
        yield job(j["title"], s, (j.get("location") or {}).get("name"), j["absolute_url"])

def lever(s):
    for j in get_json(f"https://api.lever.co/v0/postings/{s}?mode=json"):
        place = (j.get("categories") or {}).get("location") or ""
        if j.get("workplaceType") == "remote":
            place += " remote"
        yield job(j["text"], s, place, j["hostedUrl"])

def ashby(s):
    for j in get_json(f"https://api.ashbyhq.com/posting-api/job-board/{s}")["jobs"]:
        place = (j.get("location") or "") + (" remote" if j.get("isRemote") else "")
        yield job(j["title"], s, place, j["jobUrl"])

def rank(j, remote_board):
    """1 = Nigeria, 2 = open worldwide/Africa, 3 = check eligibility, None = skip."""
    place = j["location"]
    if NIGERIA.search(place) or NIGERIA.search(j["title"]):
        return 1
    if OPEN.search(re.sub(r"south africa", "", place, flags=re.I)):
        return 2
    unclear = place.strip().lower() in ("", "remote")
    if unclear and (remote_board or "remote" in place.lower()):
        return 3
    return None

def send(text):
    data = urllib.parse.urlencode({"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text,
                                   "disable_web_page_preview": "true"}).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{os.environ['TELEGRAM_TOKEN']}/sendMessage", data, timeout=30)

def main():
    try:
        with open("seen.json") as f:
            state = json.load(f)
    except FileNotFoundError:
        state = {"links": [], "remote_checked": 0}
    seen = set(state["links"])

    sources = [(nigerian_feed, u, False) for u in NIGERIA_FEEDS]
    sources += [(greenhouse, s, False) for s in GREENHOUSE]
    sources += [(lever, s, False) for s in LEVER]
    sources += [(ashby, s, False) for s in ASHBY]
    # Remote boards ask not to be polled often, so check them every 6+ hours
    manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    if manual or time.time() - state["remote_checked"] > 6 * 3600:
        sources += [(remotive, None, True), (remoteok, None, True), (weworkremotely, None, True)]
        state["remote_checked"] = time.time()

    found = {}
    report = []
    pages_ok, pages_failed = 0, []
    for fetch, arg, remote_board in sources:
        name = arg.split("/")[2] if fetch is nigerian_feed else f"{fetch.__name__} {arg or ''}".strip()
        try:
            count = 0
            for j in fetch(arg):
                count += 1
                r = rank(j, remote_board)
                if r and j["link"] and j["link"] not in seen and wanted(j["title"]):
                    found[j["link"]] = (r, j)
            if fetch in (greenhouse, lever, ashby):
                pages_ok += 1
            else:
                report.append(f"{name}: read {count} jobs")
        except Exception as e:
            if fetch in (greenhouse, lever, ashby):
                pages_failed.append(arg)
            else:
                report.append(f"{name}: FAILED ({e})")

    labels = {1: "🇳🇬 NIGERIA", 2: "🌍 OPEN TO YOU", 3: "❓ CHECK ELIGIBILITY"}
    for r, j in sorted(found.values(), key=lambda x: x[0]):
        source = " | ".join(x for x in (j["company"], j["location"]) if x)
        send(f"{labels[r]}\n{j['title']}\n{source}\n{j['link']}")
        state["links"].append(j["link"])
        time.sleep(3)

    state["links"] = state["links"][-3000:]
    with open("seen.json", "w") as f:
        json.dump(state, f)
    report.append(f"Company pages read: {pages_ok}")
    if pages_failed:
        report.append("Company pages failed: " + ", ".join(pages_failed))
    summary = f"Radar check done. {len(found)} new design jobs.\n" + "\n".join(report)
    print(summary)
    send(summary)

if __name__ == "__main__":
    main()
