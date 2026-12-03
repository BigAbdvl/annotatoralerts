"""micro1 Job Alerts bot.

Reads micro1's public job feed, compares it with the last run (seen.json),
and posts new jobs and pay changes to a Telegram channel.

Settings come from GitHub Secrets (environment variables):
  FEED_CURL       Chrome "Copy as cURL (bash)" of the portal request (preferred)
  FEED_URL        full Request URL of the "portal?page=1&limit=18&key=..." request
  BOT_TOKEN       Telegram bot token from @BotFather
  CHANNEL_ID      your channel username, e.g. @micro1jobalerts
  REFERRAL_CODE   (optional) your micro1 referral code, added to Apply links
  POST_ON_FIRST_RUN (optional) "true" to post every job on the first run
  FEED_BODY       (optional) the Request Payload the browser sends, if not {}
"""

import json
import re
import shlex
import os
import sys
import time
import html
import urllib.parse
import urllib.request

STATE_FILE = "seen.json"
PAGE_SIZE = 50
MAX_POSTS_PER_RUN = 25  # avoids flooding the channel
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")


def env(name, required=True, default=""):
    value = os.environ.get(name, default).strip()
    if required and not value:
        sys.exit(f"Missing setting: {name}. Add it under Settings > Secrets and variables > Actions.")
    return value


def page_url(feed_url, page):
    # change only the page number; leave the rest of micro1's URL exactly as copied
    if re.search(r"([?&])page=\d+", feed_url):
        return re.sub(r"([?&])page=\d+", lambda m: f"{m.group(1)}page={page}", feed_url, count=1)
    sep = "&" if "?" in feed_url else "?"
    return f"{feed_url}{sep}page={page}"


def parse_curl(curl_text):
    """Turn Chrome's 'Copy as cURL' text into method, url, headers, body."""
    text = curl_text.replace("\\\n", " ").replace("^\n", " ")
    parts = shlex.split(text)
    method, url, headers, body = None, None, {}, None
    i = 1
    while i < len(parts):
        tok = parts[i]
        nxt = parts[i + 1] if i + 1 < len(parts) else ""
        if tok in ("-X", "--request"):
            method = nxt; i += 2; continue
        if tok in ("-H", "--header"):
            name, _, value = nxt.partition(":")
            name = name.strip()
            if name.lower() not in ("cookie", "content-length", "accept-encoding"):
                headers[name] = value.strip()
            i += 2; continue
        if tok in ("--data", "--data-raw", "--data-binary", "-d", "--data-ascii"):
            body = nxt.lstrip("$") if nxt.startswith("$'") else nxt
            i += 2; continue
        if tok in ("-b", "--cookie", "-u", "--user", "-A", "--user-agent", "-e", "--referer", "-o"):
            if tok in ("-A", "--user-agent"):
                headers["User-Agent"] = nxt
            if tok in ("-e", "--referer"):
                headers["Referer"] = nxt
            i += 2; continue
        if tok.startswith("http"):
            url = tok
        i += 1
    if not url:
        sys.exit("FEED_CURL has no URL - copy it again with right-click > Copy > Copy as cURL (bash).")
    method = method or ("POST" if body is not None else "GET")
    return method, url, headers, body


def get_json(url):
    curl_text = os.environ.get("FEED_CURL", "").strip()
    if curl_text:
        method, _, headers, body = parse_curl(curl_text)
    else:
        method, headers, body = "POST", {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "Origin": "https://www.micro1.ai",
            "Referer": "https://www.micro1.ai/",
        }, (os.environ.get("FEED_BODY") or "{}")
    headers.setdefault("User-Agent", UA)
    data = body.encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", "ignore")[:600]
        print(f"micro1 feed refused the request: HTTP {err.code} ({method})")
        print(f"Server said: {detail}")
        sys.exit(1)


def fetch_all_jobs(feed_url):
    jobs, page = [], 1
    while page <= 50:
        payload = get_json(page_url(feed_url, page))
        batch = payload.get("data") or []
        jobs.extend(batch)
        total = payload.get("total") or 0
        if not batch or len(jobs) >= total:
            break
        page += 1
        time.sleep(1)
    print(f"Fetched {len(jobs)} jobs")
    return jobs


def money(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return f"${number:,.0f}" if number == int(number) else f"${number:,.2f}"


def pay_text(job):
    if job.get("ideal_hourly_rate") not in (None, "", 0):
        return f"{money(job['ideal_hourly_rate'])} / hour"
    lo, hi = job.get("ideal_monthly_salary_min"), job.get("ideal_monthly_salary_max")
    if lo or hi:
        if lo and hi and lo != hi:
            return f"{money(lo)}–{money(hi)} / month"
        return f"{money(hi or lo)} / month"
    if job.get("ideal_yearly_compensation"):
        return f"{money(job['ideal_yearly_compensation'])} / year"
    return "See listing"


def nice(value, fallback="—"):
    if value in (None, "", []):
        return fallback
    return str(value).replace("_", " ").replace("-", " ").title()


def apply_link(job, referral):
    url = job.get("apply_url") or f"https://jobs.micro1.ai/post/{job.get('job_id')}"
    if referral:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}referralCode={urllib.parse.quote(referral)}"
    return url


def build_message(job, header):
    skills = job.get("skills") or []
    skills_line = ", ".join(skills[:5]) if isinstance(skills, list) else str(skills)
    lines = [
        f"<b>{header}</b>",
        "",
        f"💼 <b>{html.escape(job.get('job_name') or 'Untitled role')}</b>",
        "",
        f"💰 <b>Pay:</b> {html.escape(pay_text(job))}",
        f"🏷 <b>Domain:</b> {html.escape(nice(job.get('domain_slug')))}",
        f"🧑‍💼 <b>Role type:</b> {html.escape(nice(job.get('role_type')))}",
        f"📍 <b>Location:</b> {html.escape(nice(job.get('location_type'), 'Remote / see listing'))}",
    ]
    if skills_line:
        lines.append(f"🛠 <b>Skills:</b> {html.escape(skills_line)}")
    if job.get("date_posted"):
        lines.append(f"🗓 <b>Posted:</b> {html.escape(str(job['date_posted'])[:10])}")
    lines += ["", "👇 Apply via the button below:"]
    return "\n".join(lines)


def send(token, channel, text, url):
    body = json.dumps({
        "chat_id": channel,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": {"inline_keyboard": [[{"text": "👉 View & Apply on micro1", "url": url}]]},
    }).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=body, headers={"Content-Type": "application/json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as err:
            detail = err.read().decode("utf-8", "ignore")
            if err.code == 429:  # Telegram asks us to slow down
                wait = json.loads(detail).get("parameters", {}).get("retry_after", 30)
                time.sleep(wait + 1)
                continue
            sys.exit(f"Telegram error {err.code}: {detail}")
    sys.exit("Telegram kept rate-limiting; will retry next run.")


def fingerprint(job):
    return "|".join(str(job.get(k)) for k in (
        "ideal_hourly_rate", "ideal_monthly_salary_min",
        "ideal_monthly_salary_max", "ideal_yearly_compensation"))


def main():
    if os.environ.get("FEED_CURL", "").strip():
        feed_url = parse_curl(os.environ["FEED_CURL"])[1]
    else:
        feed_url = env("FEED_URL")
    token = env("BOT_TOKEN")
    channel = env("CHANNEL_ID")
    referral = env("REFERRAL_CODE", required=False)
    post_first = env("POST_ON_FIRST_RUN", required=False).lower() == "true"

    first_run = not os.path.exists(STATE_FILE)
    seen = {} if first_run else json.load(open(STATE_FILE))

    jobs = fetch_all_jobs(feed_url)
    if not jobs:
        sys.exit("Feed returned no jobs - check FEED_URL.")

    to_post = []
    for job in jobs:
        jid = job.get("job_id")
        if not jid:
            continue
        fp = fingerprint(job)
        if jid not in seen:
            to_post.append((job, "🆕 New micro1 Job!"))
        elif seen[jid] != fp:
            to_post.append((job, "🔄 micro1 Job Updated (pay changed)"))
        seen[jid] = fp

    if first_run and not post_first:
        print(f"First run: saved {len(seen)} jobs without posting. New jobs will post from now on.")
        to_post = []

    # newest first, capped so the channel isn't flooded
    to_post.sort(key=lambda item: str(item[0].get("date_posted") or ""), reverse=True)
    posted = 0
    for job, header in to_post[:MAX_POSTS_PER_RUN]:
        send(token, channel, build_message(job, header), apply_link(job, referral))
        posted += 1
        time.sleep(3)
    print(f"Posted {posted} message(s); {max(0, len(to_post) - posted)} skipped this run.")

    with open(STATE_FILE, "w") as f:
        json.dump(seen, f, indent=0, sort_keys=True)


if __name__ == "__main__":
    main()
