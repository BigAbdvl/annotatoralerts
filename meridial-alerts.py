"""Meridial (Invisible Technologies) Job Alerts for the Annotator Alerts channel.

Reads Invisible's public Greenhouse job board ("agency"), compares it with
meridial_seen.json, and posts new AI trainer roles to Telegram.

GitHub Secrets used:
  BOT_TOKEN    Telegram bot token
  CHANNEL_ID   e.g. @annotatoralerts
"""

import html
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

FEED_URL = "https://boards-api.eu.greenhouse.io/v1/boards/agency/jobs"
STATE_FILE = "meridial_seen.json"
MAX_POSTS_PER_RUN = 15


def env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"Missing setting: {name}. Add it under Settings > Secrets and variables > Actions.")
    return value


def fetch_jobs():
    r = subprocess.run(["curl", "-s", "--compressed", "--max-time", "60", "-w", "\n%{http_code}",
                        FEED_URL, "-H", "accept: application/json"], capture_output=True, text=True)
    body, _, code = r.stdout.rpartition("\n")
    if code.strip() != "200":
        print(f"Meridial board refused this run (HTTP {code.strip()}). Skipping; will try again next run.")
        sys.exit(0)
    jobs = json.loads(body).get("jobs", [])
    print(f"Fetched {len(jobs)} Meridial jobs")
    return jobs


def build_message(job):
    location = (job.get("location") or {}).get("name") or "Remote"
    lines = [
        "<b>🆕 New Meridial (Invisible) Job!</b>",
        "",
        f"💼 <b>{html.escape(job.get('title') or 'AI Trainer role')}</b>",
        "",
        "💰 <b>Pay:</b> See listing",
        f"📍 <b>Location:</b> {html.escape(location)}",
        "",
        "⚫ <i>Meridial by Invisible Technologies</i>",
        "",
        "👇 Apply via the button below:",
    ]
    return "\n".join(lines)


def send(token, channel, text, url):
    body = json.dumps({
        "chat_id": channel,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": {"inline_keyboard": [[{"text": "👉 View & Apply on Meridial", "url": url}]]},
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

    first_run = not os.path.exists(STATE_FILE)
    seen = set() if first_run else set(json.load(open(STATE_FILE)))
    jobs = fetch_jobs()
    if not jobs:
        print("Board returned no jobs this run. Skipping.")
        return

    if first_run:
        seen.update(str(j.get("id")) for j in jobs)
        print(f"First run: saved {len(seen)} Meridial jobs without posting. New jobs post from now on.")
    else:
        new = [j for j in jobs if str(j.get("id")) not in seen]
        new.sort(key=lambda j: str(j.get("first_published") or j.get("updated_at") or ""), reverse=True)
        print(f"{len(new)} new Meridial job(s)")
        posted = 0
        for job in new:
            if posted >= MAX_POSTS_PER_RUN:
                break  # the rest post on the next run
            if job.get("absolute_url"):
                send(token, channel, build_message(job), job["absolute_url"])
                posted += 1
                time.sleep(3)
            seen.add(str(job.get("id")))
        print(f"Posted {posted} message(s)")

    with open(STATE_FILE, "w") as f:
        json.dump(sorted(seen), f, indent=0)


if __name__ == "__main__":
    main()
