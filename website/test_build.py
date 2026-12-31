"""Check the release manual without a node or a signing key."""
import unittest

from build import ROOT, build, check


class ManualTests(unittest.TestCase):
    def test_release(self):
        files = build(ROOT.parent)
        page = files['index.html'].decode()
        self.assertIn('id="doc-start"', page)
        self.assertIn('id="doc-upgrade"', page)
        self.assertNotIn('@@', page)
        self.assertNotIn('../tests/', page)
        self.assertEqual(set(files), {
            'index.html', 'app.js', 'style.css', 'LICENSE',
            'THIRD_PARTY_NOTICES.md', 'CONTRIBUTING.md', 'SECURITY.md',
        })

    def test_wrong_version(self):
        with self.assertRaisesRegex(ValueError, 'tag'):
            build(ROOT.parent, 'not-a-release')

    def test_bad_links(self):
        for page in ('<a href="#missing">', '<a href="missing.txt">',
                     '<div id="dup"><span id="dup">'):
            with self.subTest(page=page), self.assertRaises(ValueError):
                check(page, {})


if __name__ == '__main__':
    unittest.main()
