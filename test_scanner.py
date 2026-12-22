"""Offline contract tests. Fixtures are not evidence from live providers."""
import datetime as dt
import unittest
from scanner import analyse, parse, serialise, restore

DAY = dt.date(2026, 1, 1)
KEY = b'test-only' * 4


class ReviewTests(unittest.TestCase):
    def check(self, rows, prior=None):
        return analyse(rows, DAY, prior or {}, KEY)

    def test_retry_only_if_no_eligible_rows(self):
        from scanner import gather
        from unittest.mock import Mock
        good = [([('Example', DAY)], False)]
        empty = [([], True)]
        wait = Mock()
        request = Mock(side_effect=[empty, good])
        self.assertEqual(gather(request, wait, DAY), good)
        wait.assert_called_once_with(60)
        self.assertEqual(gather(lambda: good + empty, wait, DAY), good + empty)
        self.assertEqual(wait.call_count, 1)
        self.assertEqual(gather(lambda: empty, wait, DAY), [])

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
