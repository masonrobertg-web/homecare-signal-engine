"""Public RSS monitor. Only fixed status labels cross the reporting boundary."""
import base64
import datetime as dt
import hmac
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode

STATE = Path('.state/seen.json')


def parse(body):
    if len(body) > 4_000_000 or b'<!DOCTYPE' in body.upper() or b'\0' in body:
        raise ValueError('Unsafe response')
    channel = ET.fromstring(body.decode('utf8')).find('channel')
    if channel is None:
        raise ValueError('Missing channel')
    rows, incomplete = [], False
    for item in channel.findall('item'):
        try:
            title = (item.findtext('title') or '').strip()
            date = parsedate_to_datetime(item.findtext('pubDate') or '')
            if not title or not date.tzinfo:
                raise ValueError('Missing title or zone')
            rows.append((title, date.astimezone(dt.timezone.utc).date()))
        except (ValueError, TypeError, IndexError, OverflowError):
            incomplete = True
    return rows, incomplete


def collect(query):
    params = urlencode(dict(q=query + ' when:90d', hl='en-GB', gl='GB', ceid='GB:en'))
    try:
        body = subprocess.check_output([
            '/usr/bin/curl', '-q', '-gfs', '--proto', '=https', '--max-time', '20',
            '--retry', '1', '--retry-max-time', '25', '--max-filesize', '4000000',
            '--url', 'https://news.google.com/rss/search?' + params],
            timeout=46, env={}, stderr=subprocess.DEVNULL)
        return parse(body)
    except (OSError, subprocess.SubprocessError, ValueError, ET.ParseError):
        return [], True


def analyse(rows, day, prior, key):
    """Keep the original publication date. This is not entity or event matching."""
    seen = {k: v for k, v in prior.items()
            if 0 <= (day - dt.date.fromisoformat(v)).days <= 90}
    new = []
    for title, published in rows:
        if not 0 <= (day - published).days <= 90:
            continue
        normal = ' '.join(title.casefold().split()).encode()
        token = hmac.digest(key, b'title:' + normal, 'sha256').hex()
        if token not in seen:
            seen[token] = published.isoformat()
            new.append(title)
    return seen, new


def sign(data, key):
    payload = json.dumps(data, sort_keys=True).encode()
    return hmac.digest(key, b'state:' + payload, 'sha256').hex()


def serialise(state, key):
    return json.dumps([state, sign(state, key)])


def restore(data, key):
    state, tag = json.loads(data)
    if not hmac.compare_digest(tag, sign(state, key)):
        raise ValueError('Invalid state signature')
    return state


def report(message):
    print(message)
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf8') as f:
            print(message, file=f)


def gather(request, wait, day):
    for attempt in range(2):
        if attempt:
            wait(60)
        batches = request()
        if any(0 <= (day - date).days <= 90 for batch, _ in batches for _, date in batch):
            return batches
    return []


def main():
    key = os.environ.pop('STATE_KEY').encode()
    queries = json.loads(base64.b64decode(os.environ.pop('FEED_CONFIG'), validate=True))
    if len(key) < 32 or not isinstance(queries, list) or not queries or not all(
            isinstance(q, str) and q.strip() for q in queries):
        raise ValueError('Invalid configuration')
    cold = not STATE.exists()
    prior = {} if cold else restore(STATE.read_text(), key)
    day = dt.datetime.now(dt.timezone.utc).date()
    with ThreadPoolExecutor(max_workers=4) as pool:
        batches = gather(lambda: list(pool.map(collect, queries)), time.sleep, day)
    rows = [row for batch, _ in batches for row in batch]
    if not any(0 <= (day - date).days <= 90 for _, date in rows):
        report('No usable coverage. Previous state retained.')
        return 1
    state, new = analyse(rows, day, prior, key)
    if analyse(rows, day, state, key) != (state, []):
        raise RuntimeError('Replay failed')
    STATE.parent.mkdir(exist_ok=True)
    tmp = STATE.with_suffix('.tmp')
    tmp.write_text(serialise(state, key))
    tmp.replace(STATE)
    if '--review' in sys.argv and not os.getenv('CI'):
        Path('.state/review.json').write_text(json.dumps(new, ensure_ascii=False))
    partial = any(not batch or bad for batch, bad in batches)
    report('### UK homecare · provider news')
    report('- Coverage: partial (empty or incomplete response)' if partial else '- Coverage: all configured feeds returned valid items')
    report('- State: fresh baseline' if cold else '- State: previous scan restored and authenticated')
    report('- Replay: passed, no duplicate reviews')
    report('- Provider attribution requires human review. No CRM writes.')
    if partial:
        print('::warning::Partial coverage; do not treat missing data as absence of events.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception:
        # Exceptions from clients and parsers may contain query text or article data.
        print('Scan aborted. Check configuration, inputs and cache integrity.', file=sys.stderr)
        sys.exit(1)
