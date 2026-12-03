"""SME Careers Job Alerts for the Annotator Alerts Telegram channel.

Reads SME Careers' public job feed (the request that passed the
"Feed connection test"), compares it with sme_seen.json, and posts new jobs
and pay changes to Telegram.

GitHub Secrets used:
  BOT_TOKEN      Telegram bot token
  CHANNEL_ID     e.g. @annotatoralerts
  SME_CURL       the single clean "curl '...open?page=1&size=25...' -H ..." line
  SME_JOB_LINK   (optional) link pattern for each job, e.g.
                 https://sme.careers/jobs/{id}   ({id} = jobPostingId, {key} = externalKey)
                 If not set, the button opens the SME Careers job list.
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

STATE_FILE = "sme_seen.json"
MAX_POSTS_PER_RUN = 25
DEFAULT_LINK = "https://sme.careers/?show_public=1"
HEADERS = ["-H", "accept: application/json",
           "-H", "origin: https://sme.careers",
           "-H", "referer: https://sme.careers/"]


def env(name, required=True):
    value = os.environ.get(name, "").strip()
    if required and not value:
        sys.exit(f"Missing setting: {name}. Add it under Settings > Secrets and variables > Actions.")
    return value


def feed_url_from_curl(curl_text):
    match = re.search(r"https?://[^\s'\"]+", curl_text)
    if not match:
        sys.exit("SME_CURL has no https:// address in it.")
    return match.group(0)


def with_page(url, page):
    if re.search(r"([?&])page=\d+", url):
        return re.sub(r"([?&])page=\d+", lambda m: f"{m.group(1)}page={page}", url, count=1)
    return url + ("&" if "?" in url else "?") + f"page={page}"


def get(url):
    cmd = ["curl", "--silent", "--show-error", "--compressed", "--max-time", "60",
           "--write-out", "\n%{http_code}", url] + HEADERS
    result = subprocess.run(cmd, capture_output=True, text=True)
    body, _, code = result.stdout.rpartition("\n")
    if code.strip() != "200":
        print(f"SME Careers refused the request: HTTP {code.strip()} {result.stderr.strip()}")
        print(body[:500])
        sys.exit(1)
    return json.loads(body)


def fetch_jobs(base_url):
    size_match = re.search(r"[?&]size=(\d+)", base_url)
    size = int(size_match.group(1)) if size_match else 25
    jobs, seen_ids = [], set()
    for page in range(1, 61):
        batch = get(with_page(base_url, page)).get("data") or []
        new = [j for j in batch if j.get("jobPostingId") not in seen_ids]
        if not new:
            break  # empty page, or the feed ignored the page number
        for j in new:
            seen_ids.add(j.get("jobPostingId"))
        jobs.extend(new)
        if len(batch) < size:
            break
        time.sleep(1)
    print(f"Fetched {len(jobs)} SME Careers jobs")
    return jobs


def money(value):
    number = float(value)
    return f"${number:,.0f}" if number == int(number) else f"${number:,.2f}"


def pay_text(job):
    lo = job.get("hourlyRateMin") if job.get("hourlyRateMin") is not None else job.get("rateMin")
    hi = job.get("hourlyRateMax") if job.get("hourlyRateMax") is not None else job.get("rateMax")
    unit = "hour" if (job.get("hourlyRateMax") is not None or job.get("payUnit") == "hourly") \
        else str(job.get("payUnit") or "task").replace("ly", "")
    currency = job.get("currencyCode") or "USD"
    suffix = "" if currency == "USD" else f" {currency}"
    try:
        if lo and hi and float(lo) != float(hi):
            return f"{money(lo)}–{money(hi)}{suffix} / {unit}"
        if hi:
            return f"Up to {money(hi)}{suffix} / {unit}"
        if lo:
            return f"From {money(lo)}{suffix} / {unit}"
    except (TypeError, ValueError):
        pass
    return "See listing"


def countries_text(job):
    names = [c.get("name") for c in (job.get("countries") or []) if c.get("name")]
    names = [n.replace("The United States of America", "USA").replace("United States of America", "USA")
             for n in names]
    if not names:
        return "See listing"
    if len(names) > 3:
        return ", ".join(names[:3]) + f" +{len(names) - 3} more"
    return ", ".join(names)


def job_link(job, pattern):
    if not pattern:
        return DEFAULT_LINK
    return pattern.replace("{id}", str(job.get("jobPostingId", ""))).replace("{key}", str(job.get("externalKey", "")))


def build_message(job, header):
    skills = [s.get("name") for s in (job.get("skills") or []) if isinstance(s, dict) and s.get("name")]
    lines = [
        f"<b>{header}</b>",
        "",
        f"💼 <b>{html.escape(job.get('title') or 'Untitled role')}</b>",
        "",
        f"💰 <b>Pay:</b> {html.escape(pay_text(job))}",
        f"⏱ <b>Type:</b> {html.escape(str(job.get('employmentType') or 'contract').title())}, "
        f"{html.escape(str(job.get('workLocation') or 'remote').title())}",
        f"🌍 <b>Countries:</b> {html.escape(countries_text(job))}",
    ]
    if skills:
        lines.append(f"🛠 <b>Skills:</b> {html.escape(', '.join(skills[:5]))}")
    lines += ["", "🟢 <i>SME Careers</i>", "", "👇 Apply via the button below:"]
    return "\n".join(lines)


def send(token, channel, text, url):
    body = json.dumps({
        "chat_id": channel,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": {"inline_keyboard": [[{"text": "👉 View & Apply on SME Careers", "url": url}]]},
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


def fingerprint(job):
    return f"{job.get('hourlyRateMin')}|{job.get('hourlyRateMax')}|{job.get('rateMin')}|{job.get('rateMax')}"


def main():
    token = env("BOT_TOKEN")
    channel = env("CHANNEL_ID")
    base_url = feed_url_from_curl(env("SME_CURL"))
    link_pattern = env("SME_JOB_LINK", required=False)

    first_run = not os.path.exists(STATE_FILE)
    seen = {} if first_run else json.load(open(STATE_FILE))

    to_post = []
    for job in fetch_jobs(base_url):
        jid = job.get("jobPostingId")
        if not jid:
            continue
        fp = fingerprint(job)
        if jid not in seen:
            to_post.append((job, "🆕 New SME Careers Job!"))
        elif seen[jid] != fp:
            to_post.append((job, "🔄 SME Careers Job Updated (pay changed)"))
        seen[jid] = fp

    if first_run:
        print(f"First run: saved {len(seen)} jobs without posting. New jobs post from now on.")
        to_post = []

    posted = 0
    for job, header in to_post[:MAX_POSTS_PER_RUN]:
        send(token, channel, build_message(job, header), job_link(job, link_pattern))
        posted += 1
        time.sleep(3)
    print(f"Posted {posted} message(s); {max(0, len(to_post) - posted)} held back to avoid flooding.")

    with open(STATE_FILE, "w") as f:
        json.dump(seen, f, indent=0, sort_keys=True)


if __name__ == "__main__":
    main()
