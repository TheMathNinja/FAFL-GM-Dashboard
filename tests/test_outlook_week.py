import json
from pathlib import Path
import unittest
from html.parser import HTMLParser


class Outlook(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.options = []
        self.feed(path.read_text(encoding='utf8'))

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'option' and attrs.get('value', '').startswith('week-'):
            self.options.append(attrs['value'])
            if 'selected' in attrs:
                self.selected = attrs['value']
        if tag == 'iframe' and attrs.get('title') == 'Playoff Bracket':
            self.bracket = attrs['src'].split('?')[0]


class OutlookTest(unittest.TestCase):
    def test_published_outlooks_match_bracket_weeks(self):
        folder = Path(__file__).resolve().parents[1] / 'docs/playoff-picture'
        latest = json.loads((folder / 'bracket-data.json').read_text())['completedWeek'] + 1
        options = [f'week-{w:02}.html' for w in range(latest, 1, -1)]
        self.assertEqual((folder / 'index.html').read_bytes(), (folder / options[0]).read_bytes())
        for week, filename in enumerate(reversed(options), 2):
            page = Outlook(folder / filename)
            self.assertEqual(page.selected, filename)
            self.assertEqual(page.options, options)
            self.assertEqual(page.bracket, f'bracket-week-{week:02}.html')
            self.assertTrue((folder / page.bracket).exists())
