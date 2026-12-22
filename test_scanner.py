"""Offline contract tests. Fixtures are not evidence from live providers."""
import datetime as dt
import unittest
from scanner import analyse, parse, serialise, restore

DAY = dt.date(2026, 1, 1)
KEY = b'test-only' * 4


class ReviewTests(unittest.TestCase):
    def check(self, rows, prior=None):
        return analyse(rows, DAY, prior or {}, KEY)

    def test_retry_is_local(self):
        from scanner import collect
        from unittest.mock import Mock
        wait = Mock()
        quiet = b'<rss><channel/></rss>'
        request = Mock(side_effect=[(503, b''), (200, quiet)])
        self.assertEqual(collect('test', DAY, request, wait).status, 'quiet')
        wait.assert_called_once_with(10)
        self.assertEqual(request.call_count, 2)
        for code, label in [(429, 'rate limit'), (403, 'HTTP error'), (200, 'invalid RSS')]:
            request = Mock(return_value=(code, b'oops'))
            self.assertEqual(collect('test', DAY, request, wait).status, label)
            request.assert_called_once()

    def test_coverage(self):
        from scanner import Batch, health
        for labels, expected in [('quiet', 'quiet'), ('quiet,timeout', 'failed'),
                                 ('ok,quiet', 'complete'), ('ok,stale', 'partial'),
                                 ('ok,timeout,timeout', 'failed')]:
            batches = [Batch(x, [1] if x == 'ok' else []) for x in labels.split(',')]
            self.assertEqual(health(batches), expected)

    def test_stale_and_invalid(self):
        from scanner import collect
        xml = b'<rss><channel><item><title>X</title><pubDate>Wed, 01 Jan 2025 00:00:00 GMT</pubDate></item></channel></rss>'
        self.assertEqual(collect('test', DAY, lambda _: (200, xml)).status, 'stale')
        bad = b'<rss><channel><item/></channel></rss>'
        self.assertEqual(collect('test', DAY, lambda _: (200, bad)).status, 'malformed items')

    def test_duplicate_across_feeds(self):
        state, new = self.check([('Example story', DAY), (' EXAMPLE   Story ', DAY)])
        self.assertEqual(len(new), 1)
        self.assertEqual(len(state), 1)

    def test_second_pass(self):
        rows = [('Example', DAY)]
        state, _ = self.check(rows)
        self.assertEqual(self.check(rows, state), (state, []))

    def test_publication_window(self):
        rows = [(str(i), DAY - dt.timedelta(days=i)) for i in [-1, 0, 90, 91]]
        self.assertEqual(self.check(rows)[1], ['0', '90'])

    def test_cache_authentication(self):
        state, _ = self.check([('Example', DAY)])
        data = serialise(state, KEY)
        self.assertNotIn('Example', data)
        self.assertEqual(restore(data, KEY), state)
        with self.assertRaises(ValueError):
            restore(data.replace('2026', '2025'), KEY)

    def test_malformed_feed(self):
        with self.assertRaises(ValueError):
            parse(b'<!DOCTYPE rss><rss/>')
        self.assertEqual(parse(b'<rss><channel><item/></channel></rss>'), ([], True))

    def test_utc_conversion(self):
        xml = b'<rss><channel><item><title>Example</title><pubDate>Fri, 02 Jan 2026 00:15:00 +0100</pubDate></item></channel></rss>'
        self.assertEqual(parse(xml), ([('Example', DAY)], False))

    def test_republication_is_not_new(self):
        prior, _ = self.check([('Example', DAY - dt.timedelta(days=2))])
        self.assertEqual(self.check([('Example', DAY)], prior), (prior, []))


if __name__ == '__main__':
    unittest.main()
