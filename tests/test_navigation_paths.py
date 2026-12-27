import re
import unittest
from pathlib import Path

class ArchiveNavigation(unittest.TestCase):
    def test_public_archive(self):
        root=Path(__file__).resolve().parents[1]/'docs'
        path=root/'downloads/commissioner-alerts/clean/index.html'
        html=path.read_text()
        base=re.search("<base href='([^']+)'",html)
        self.assertIsNotNone(base)
        folder=(path.parent/base[1]).resolve()
        self.assertEqual(root,folder)
        links=re.findall("(?:href|src)='([^']+)'",html)
        self.assertIn('index.html',links)
        for link in links:
            if not link.startswith(('https:', '#', '../')):
                self.assertTrue((folder/link.split('?')[0]).is_file(),link)
