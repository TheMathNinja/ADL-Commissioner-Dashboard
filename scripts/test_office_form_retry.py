"""Exercise the deployed inline form reader without login, writes, or network."""
import ast
import io
from pathlib import Path
import textwrap
import unittest
from unittest.mock import Mock, call
import urllib.error
import urllib.request


class OfficeRetry(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / '.github/workflows/league-office-mfl-renewal.yml'
        source = textwrap.dedent(path.read_text().split("<<'PY'\n")[1].split('\n          PY')[0])
        tree = ast.parse(source)
        self.opener, self.time = Mock(), Mock()
        scope = dict(urllib=urllib, opener=self.opener, time=self.time, lineup='https://example.org/lineup')
        tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'read_form']
        exec(compile(tree, str(path), 'exec'), scope)
        self.read = scope['read_form']

    def test_recovery(self):
        self.opener.open.side_effect = [urllib.error.URLError(TimeoutError()),
            urllib.error.HTTPError('', 521, '', {}, None), io.BytesIO(b'form')]
        self.assertEqual(self.read('test'), 'form')
        self.assertEqual(self.time.sleep.call_args_list, [call(3), call(9)])
        for args, _ in self.opener.open.call_args_list:
            self.assertEqual(args[0].get_method(), 'GET')
            self.assertEqual(args[0].get_header('Cookie'), 'test')

    def test_exhaustion(self):
        self.opener.open.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.read('test')
        self.assertEqual(self.opener.open.call_count, 3)

    def test_access_and_backoff(self):
        for code in [401, 403, 429, 503]:
            headers = {'Retry-After': '120'} if code == 503 else {}
            self.opener.open.side_effect = urllib.error.HTTPError('', code, '', headers, None)
            with self.assertRaises(urllib.error.HTTPError):
                self.read('test')
        self.time.sleep.assert_not_called()


if __name__ == '__main__':
    unittest.main()
