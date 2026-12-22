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
from urllib.parse import urlencode, urlsplit
from typing import NamedTuple

STATE = Path('.state/seen.json')


def articles(body):
    if len(body) > 4_000_000 or b'<!DOCTYPE' in body.upper() or b'\0' in body:
        raise ValueError('Unsafe response')
    root = ET.fromstring(body.decode('utf8'))
    channel = root.find('channel') if root.tag == 'rss' else None
    if channel is None:
        raise ValueError('Missing channel')
    rows, incomplete = [], False
    for item in channel.findall('item'):
        try:
            title = (item.findtext('title') or '').strip()
            date = parsedate_to_datetime(item.findtext('pubDate') or '')
            if not title or not date.tzinfo:
                raise ValueError('Missing title or zone')
            link = (item.findtext('link') or '').strip()
            parts = urlsplit(link)
            if parts.scheme != 'https' or parts.netloc != 'news.google.com':
                link = ''
            rows.append((title, date.astimezone(dt.timezone.utc).date(), link,
                         (item.findtext('source') or '').strip()))
        except (ValueError, TypeError, IndexError, OverflowError):
            incomplete = True
    return rows, incomplete


def parse(body):
    rows, bad = articles(body)
    return [row[:2] for row in rows], bad


class Batch(NamedTuple):
    status: str
    rows: list
    retried: bool = False


def fetch(query):
    params = urlencode(dict(q=query + ' when:90d', hl='en-GB', gl='GB', ceid='GB:en'))
    try:
        result = subprocess.run([
            '/usr/bin/curl', '-q', '-gs', '--proto', '=https', '--max-time', '20',
            '--max-filesize', '4000000', '-w', '%{http_code}',
            '--url', 'https://news.google.com/rss/search?' + params],
            timeout=25, env={}, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if result.returncode:
            return (408 if result.returncode == 28 else 0), b''
        return int(result.stdout[-3:]), result.stdout[:-3]
    except subprocess.TimeoutExpired:
        return 408, b''
    except (OSError, ValueError):
        return 0, b''


def collect(query, day, request=fetch, wait=time.sleep):
    code, body = request(query)
    retry = code in (0, 408) or 500 <= code < 600
    if retry:
        wait(10)
        code, body = request(query)
    if code != 200:
        status = {0: 'transport', 408: 'timeout', 429: 'rate limit'}.get(code, 'HTTP error')
        return Batch(status, [], retry)
    try:
        rows, bad = articles(body)
    except (ValueError, ET.ParseError, LookupError):
        return Batch('invalid RSS', [], retry)
    valid = [row for row in rows if 0 <= (day - row[1]).days <= 90]
    if bad or any(row[1] > day for row in rows):
        status = 'malformed items'
    elif valid:
        status = 'ok'
    else:
        status = 'stale' if rows else 'quiet'
    return Batch(status, valid, retry)


def health(batches):
    if not batches:
        return 'failed'
    if all(b.status == 'quiet' for b in batches):
        return 'quiet'
    usable = sum(bool(b.rows) or b.status == 'quiet' for b in batches)
    if not any(b.rows for b in batches) or usable * 2 < len(batches):
        return 'failed'
    return 'complete' if all(b.status in ('ok', 'quiet') for b in batches) else 'partial'


def gather(queries, day):
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(lambda query: collect(query, day), queries))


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


def main():
    key = os.environ.pop('STATE_KEY').encode()
    queries = json.loads(base64.b64decode(os.environ.pop('FEED_CONFIG'), validate=True))
    if len(key) < 32 or not isinstance(queries, list) or not queries or not all(
            isinstance(q, str) and q.strip() for q in queries):
        raise ValueError('Invalid configuration')
    cold = not STATE.exists()
    prior = {} if cold else restore(STATE.read_text(), key)
    day = dt.datetime.now(dt.timezone.utc).date()
    batches = gather(queries, day)
    coverage = health(batches)
    report('### UK homecare · provider news')
    report('- Coverage: ' + coverage)
    report('- Feed conditions: ' + ', '.join(sorted({b.status for b in batches})))
    report('- Transient retry: ' + ('used' if any(b.retried for b in batches) else 'not required'))
    if coverage == 'failed':
        report('Insufficient coverage. Previous state retained.')
        return 1
    rows = [row[:2] for batch in batches for row in batch.rows]
    state, new = analyse(rows, day, prior, key)
    if analyse(rows, day, state, key) != (state, []):
        raise RuntimeError('Replay failed')
    STATE.parent.mkdir(exist_ok=True)
    tmp = STATE.with_suffix('.tmp')
    tmp.write_text(serialise(state, key))
    tmp.replace(STATE)
    if '--review' in sys.argv and not os.getenv('CI'):
        Path('.state/review.json').write_text(json.dumps(new, ensure_ascii=False))
    report('- State: fresh baseline' if cold else '- State: previous scan restored and authenticated')
    report('- Replay: passed, no duplicate reviews')
    report('- Provider attribution requires human review. No CRM writes.')
    if coverage == 'partial':
        print('::warning::Partial coverage; do not treat missing data as absence of events.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception:
        # Exceptions from clients and parsers may contain query text or article data.
        print('Scan aborted. Check configuration, inputs and cache integrity.', file=sys.stderr)
        sys.exit(1)
