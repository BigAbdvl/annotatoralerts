"""Mercor Job Alerts bot for the Annotator Alerts Telegram channel.

Every run: downloads Mercor's public job list (the same request that passed
the "Mercor connection test"), compares it with mercor_seen.json, and posts
new jobs and updated/reopened jobs to Telegram.

GitHub Secrets used:
  BOT_TOKEN              Telegram bot token from @BotFather
  CHANNEL_ID             e.g. @annotatoralerts
  MERCOR_REFERRAL_CODE   (optional) your Mercor referral code
"""

import html
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

FEED_URL = "https://aws.api.mercor.com/work/listings-explore-page"
STATE_FILE = "mercor_seen.json"
MAX_POSTS_PER_RUN = 25


def env(name, required=True):
    value = os.environ.get(name, "").strip()
    if required and not value:
        sys.exit(f"Missing setting: {name}. Add it under Settings > Secrets and variables > Actions.")
    return value


def fetch_listings():
    # Same request as the successful connection test (curl, same headers).
    cmd = ["curl", "--silent", "--show-error", "--compressed", "--max-time", "60",
           "--write-out", "\n%{http_code}", FEED_URL,
           "-H", "accept: application/json",
           "-H", "origin: https://work.mercor.com",
           "-H", "referer: https://work.mercor.com/"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    body, _, code = result.stdout.rpartition("\n")
    if code.strip() != "200":
        print(f"Mercor refused the request: HTTP {code.strip()} {result.stderr.strip()}")
        print(body[:500])
        sys.exit(1)
    data = json.loads(body)
    listings = data.get("listings", []) if isinstance(data, dict) else data
    print(f"Fetched {len(listings)} Mercor listings")
    return listings


def is_open(job):
    return (job.get("status") == "active"
            and not job.get("isPrivate")
            and not job.get("disableApplications")
            and not job.get("deletedAt"))


def money(value):
    number = float(value)
    return f"${number:,.0f}" if number == int(number) else f"${number:,.2f}"


def pay_text(job):
    lo, hi = job.get("rateMin"), job.get("rateMax")
    unit = {"hourly": "hour", "weekly": "week", "monthly": "month",
            "yearly": "year", "annual": "year"}.get(
        str(job.get("payRateFrequency") or "hourly").lower(), "hour")
    try:
        if lo and hi and float(lo) != float(hi):
            return f"{money(lo)}–{money(hi)} / {unit}"
        if lo or hi:
            return f"{money(hi or lo)} / {unit}"
    except (TypeError, ValueError):
        pass
    return "See listing"


def commitment_text(job):
    kind = str(job.get("commitment") or "").replace("_", " ").strip()
    hours = job.get("hoursPerWeek")
    if kind and hours:
        return f"{kind} ({hours} hrs/wk)"
    if hours:
        return f"{hours} hrs/wk"
    return kind or "See listing"


def slots_text(job):
    left, total = job.get("remainingSlots"), job.get("maxFutureHcg")
    if left is None:
        return None
    if total:
        return f"{left} (Total quota: {total})"
    return str(left)


def apply_link(job, referral):
    url = f"https://work.mercor.com/jobs/{job['listingId']}"
    if referral:
        url += "?referralCode=" + urllib.parse.quote(referral)
    return url


def build_message(job, header):
    lines = [
        f"<b>{header}</b>",
        "",
        f"💼 <b>{html.escape(job.get('title') or 'Untitled role')}</b>",
        "",
        f"💰 <b>Pay:</b> {html.escape(pay_text(job))}",
        f"⏱ <b>Commitment:</b> {html.escape(commitment_text(job))}",
        f"🏷 <b>Domain:</b> {html.escape(job.get('listingDomain') or '—')}",
        f"📍 <b>Location:</b> {html.escape(job.get('location') or 'Remote')}",
    ]
    slots = slots_text(job)
    if slots:
        lines.append(f"👥 <b>Slots left:</b> {html.escape(slots)}")
    lines += ["", "🟣 <i>Mercor</i>", "", "👇 Apply via the button below:"]
    return "\n".join(lines)


def send(token, channel, text, url):
    body = json.dumps({
        "chat_id": channel,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": {"inline_keyboard": [[{"text": "👉 View & Apply on Mercor", "url": url}]]},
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
    referral = env("MERCOR_REFERRAL_CODE", required=False)

    first_run = not os.path.exists(STATE_FILE)
    seen = {} if first_run else json.load(open(STATE_FILE))

    to_post = []
    for job in fetch_listings():
        jid = job.get("listingId")
        if not jid or not is_open(job):
            continue
        version = job.get("version") or 0
        if jid not in seen:
            to_post.append((job, "🆕 New Mercor Job!"))
        elif version > seen[jid]:
            to_post.append((job, f"🔄 Mercor Job Reopened / Updated (v{version})"))
        seen[jid] = version

    if first_run:
        print(f"First run: saved {len(seen)} open jobs without posting. New and updated jobs post from now on.")
        to_post = []
        # one welcome post confirms the bot token and channel are set up correctly
        send(token, channel,
             "<b>✅ Annotator Alerts is live</b>\n\nNew and reopened Mercor jobs will be posted here automatically.\n\n"
             "<i>Independent channel, not affiliated with Mercor.</i>",
             "https://work.mercor.com/explore" + (f"?referralCode={urllib.parse.quote(referral)}" if referral else ""))

    to_post.sort(key=lambda item: str(item[0].get("postedAt") or ""), reverse=True)
    posted = 0
    for job, header in to_post[:MAX_POSTS_PER_RUN]:
        send(token, channel, build_message(job, header), apply_link(job, referral))
        posted += 1
        time.sleep(3)
    print(f"Posted {posted} message(s); {max(0, len(to_post) - posted)} held back to avoid flooding.")

    with open(STATE_FILE, "w") as f:
        json.dump(seen, f, indent=0, sort_keys=True)


if __name__ == "__main__":
    main()
