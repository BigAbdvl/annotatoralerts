"""micro1 Job Alerts (sitemap version) for the Annotator Alerts Telegram channel.

micro1 publishes every open job page in https://jobs.micro1.ai/sitemap.xml
(its robots.txt allows all readers). Each run, this bot reads the sitemap,
finds job pages it hasn't seen (saved in micro1_seen.json), reads only those
new pages for the title and skills, and posts them to Telegram.

GitHub Secrets used:
  BOT_TOKEN         Telegram bot token
  CHANNEL_ID        e.g. @annotatoralerts
  MICRO1_JOB_LINK   (optional) link pattern for the Apply button, {id} = job id, e.g.
                    https://jobs.micro1.ai/post/{id}?referralCode=YOUR-CODE
                    If not set, the button opens https://jobs.micro1.ai/post/{id}
"""

import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

SITEMAP = "https://jobs.micro1.ai/sitemap.xml"
STATE_FILE = "micro1_seen.json"
MAX_POSTS_PER_RUN = 15
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")


def env(name, required=True):
    value = os.environ.get(name, "").strip()
    if required and not value:
        sys.exit(f"Missing setting: {name}. Add it under Settings > Secrets and variables > Actions.")
    return value


def fetch(url):
    r = subprocess.run(["curl", "-sL", "--max-time", "30", "-A", UA, "-w", "\n%{http_code}", url],
                       capture_output=True, text=True)
    body, _, code = r.stdout.rpartition("\n")
    return code.strip(), body


def sitemap_ids():
    code, xml = fetch(SITEMAP)
    if code != "200":
        # micro1 refuses some GitHub servers but not others; skip quietly, retry next run
        print(f"micro1 sitemap refused this run (HTTP {code}). Skipping; will try again next run.")
        sys.exit(0)
    ids = re.findall(r"<loc>https://jobs\.micro1\.ai/post/([^<\s/]+)/?</loc>", xml)
    print(f"Sitemap lists {len(ids)} micro1 job pages")
    if not ids:
        sys.exit("Sitemap had no job pages - micro1 may have changed its format.")
    return ids


def meta(page, prop):
    m = re.search(r'<meta[^>]+(?:property|name)="%s"[^>]+content="([^"]*)"' % re.escape(prop), page)
    return html.unescape(m.group(1)).strip() if m else ""


def job_details(job_id):
    code, page = fetch(f"https://jobs.micro1.ai/post/{job_id}")
    if code != "200":
        return None
    title = meta(page, "og:title")
    if not title:
        t = re.search(r"<title[^>]*>(.*?)</title>", page, re.S)
        title = html.unescape(t.group(1)).strip() if t else ""
    title = re.sub(r"\s*\|\s*Apply on Job\s*$", "", title).strip()
    desc = meta(page, "og:description") or meta(page, "description")
    skills = []
    m = re.search(r"Required Skills:\s*(.*)", desc)
    if m:
        skills = [s.strip() for s in m.group(1).split(",") if s.strip()]
    return {"title": title or "New micro1 role", "skills": skills}


def build_message(details):
    lines = [
        "<b>🆕 New micro1 Job!</b>",
        "",
        f"💼 <b>{html.escape(details['title'])}</b>",
        "",
        "💰 <b>Pay:</b> See listing",
        "📍 <b>Location:</b> Remote",
    ]
    if details["skills"]:
        lines.append(f"🛠 <b>Skills:</b> {html.escape(', '.join(details['skills'][:5]))}")
    lines += ["", "🔵 <i>micro1</i>", "", "👇 Apply via the button below:"]
    return "\n".join(lines)


def send(token, channel, text, url):
    body = json.dumps({
        "chat_id": channel,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": {"inline_keyboard": [[{"text": "👉 View & Apply on micro1", "url": url}]]},
    }).encode("utf-8")
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage",
                                 data=body, headers={"Content-Type": "application/json"})
    for _ in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as err:
            detail = err.read().decode("utf-8", "ignore")
            if err.code == 429:
                wait = json.loads(detail).get("parameters", {}).get("retry_after", 30)
                time.sleep(wait + 1)
                continue
            sys.exit(f"Telegram error {err.code}: {detail}")
    sys.exit("Telegram kept rate-limiting; will retry next run.")


def main():
    token = env("BOT_TOKEN")
    channel = env("CHANNEL_ID")
    pattern = env("MICRO1_JOB_LINK", required=False) or "https://jobs.micro1.ai/post/{id}"

    first_run = not os.path.exists(STATE_FILE)
    seen = set() if first_run else set(json.load(open(STATE_FILE)))
    ids = sitemap_ids()

    if first_run:
        seen.update(ids)
        print(f"First run: saved {len(ids)} micro1 jobs without posting. New jobs post from now on.")
    else:
        new_ids = [i for i in ids if i not in seen]
        print(f"{len(new_ids)} new micro1 job(s)")
        posted = 0
        for job_id in new_ids:
            if posted >= MAX_POSTS_PER_RUN:
                break  # the rest are posted on the next run
            details = job_details(job_id)
            if not details:
                continue  # page refused this run; retried next run
            seen.add(job_id)
            send(token, channel, build_message(details), pattern.replace("{id}", job_id))
            posted += 1
            time.sleep(3)
        print(f"Posted {posted} message(s)")

    with open(STATE_FILE, "w") as f:
        json.dump(sorted(seen), f, indent=0)


if __name__ == "__main__":
    main()
