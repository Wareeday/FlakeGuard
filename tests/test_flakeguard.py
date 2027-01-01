import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from src import flakeguard as fg

ROOT = Path(__file__).resolve().parents[1]


class FlakeGuardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / 'history.sqlite'
        self.db = fg.connect(self.path)
        self.addCleanup(self.db.close)

    def parse(self, cases):
        path = self.root / 'sample.xml'
        path.write_text(f'<testsuite name="suite">{cases}</testsuite>', encoding='utf-8')
        return fg.collect([path])

    def save(self, run, body='', revision='abc', scope='default'):
        rows = self.parse(f'<testcase name="cart" time="0.3">{body}</testcase>')
        return fg.record(self.db, scope, run, revision, rows)

    def report(self, window=30):
        return fg.report(self.db, 'default', window)

    def cli(self, *args):
        return subprocess.run([sys.executable, '-I', str(ROOT / 'src/flakeguard.py'),
                               *args, '--db', str(self.path)], text=True, capture_output=True)

    def test_revision_match_and_new_gate(self):
        self.save('a', '<failure/>')
        self.save('b')
        data = self.report()
        self.assertEqual(data['new'], 1)
        self.assertEqual(data['tests'][0]['rate'], 50)
        self.assertEqual(data['tests'][0]['evidence'], ['abc'])
        self.assertEqual(self.cli('report', '--fail-on', 'new').returncode, 1)
        self.save('c')
        self.assertEqual(self.cli('report', '--fail-on', 'new').returncode, 0)
        self.assertEqual(self.cli('report', '--fail-on', 'any').returncode, 1)

    def test_different_revisions_are_mixed(self):
        self.save('a', '<failure/>')
        self.save('b', revision='def')
        self.assertEqual(self.report()['counts']['Mixed'], 1)

    def test_no_implicit_revision_match(self):
        self.save('a', '<failure/>', '')
        self.save('b', '', '')
        self.assertEqual(self.report()['counts']['Flaky'], 0)

    def test_skips_excluded_from_rate(self):
        self.save('a', '<skipped/>')
        self.assertIsNone(self.report()['tests'][0]['rate'])
        self.save('b', '<error/>')
        self.assertEqual(self.report()['tests'][0]['rate'], 100)

    def test_repeat_import_is_idempotent(self):
        self.assertTrue(self.save('same'))
        self.assertFalse(self.save('same'))
        with self.assertRaisesRegex(ValueError, 'already used'):
            self.save('same', '<failure/>')
        self.assertEqual(self.report()['runs'], 1)

    def test_nested_suite_namespace_and_retry(self):
        path = self.root / 'nested.xml'
        path.write_text('<testsuites xmlns="urn:xml"><testsuite name="one"><testsuite name="two">'
                        '<testcase name="x"><flakyFailure/><flakyError/></testcase>'
                        '</testsuite></testsuite></testsuites>')
        fg.record(self.db, 'default', 'one', '', fg.collect([path, self.root]))
        test = self.report()['tests'][0]
        self.assertEqual(test['suites'], ['one', 'two'])
        self.assertEqual((test['failed'], test['passed']), (2, 1))

    def test_same_name_different_class(self):
        rows = self.parse('<testcase classname="a" name="x"/><testcase classname="b" name="x"/>')
        self.assertEqual(len(rows), 2)

    def test_same_run_retries_and_rerun_failure(self):
        rows = self.parse('<testcase name="x"/><testcase name="x"><failure/><rerunFailure/></testcase>')
        fg.record(self.db, 'default', 'a', '', rows)
        self.assertEqual(self.report()['tests'][0]['trail'], '±')
        self.assertEqual(self.report()['tests'][0]['failed'], 2)

    def test_scope_and_window_isolation(self):
        self.save('a', '<failure/>')
        self.save('a', scope='windows')
        self.assertEqual(self.report()['counts']['Failing'], 1)
        self.save('b')
        self.assertEqual(self.report(1)['counts']['Passing'], 1)
        self.assertEqual(self.report(2)['counts']['Flaky'], 1)
        self.save('c')
        self.assertEqual(self.report(2)['counts']['Flaky'], 0)

    def test_invalid_reports_rejected(self):
        for case in ['', '<testcase/>', '<testcase name="a" time="NaN"/>',
                     '<testcase name="b" time="-1"/>', '<broken>']:
            with self.subTest(case=case), self.assertRaises((ET.ParseError, ValueError)):
                self.parse(case)

    def test_unsafe_entities_rejected(self):
        path = self.root / 'bad.xml'
        path.write_text('<!DOCTYPE t [<!ENTITY x "text">]><testsuite/>')
        with self.assertRaisesRegex(ValueError, 'DTD'):
            fg.collect([path])

    def test_escaped_output_and_private_failure_text(self):
        rows = self.parse('<testcase name="&lt;/script&gt;|@team"><failure>secret text</failure></testcase>')
        fg.record(self.db, 'default', 'run', '', rows)
        data = self.report()
        self.assertNotIn('secret text', json.dumps(data))
        self.assertNotIn('</script>|@team', fg.dashboard(data))
        self.assertNotIn('|@team', fg.markdown(data))
        self.assertIn(r'\u003c/script\u003e', fg.dashboard(data))

    def test_bad_import_does_not_partially_record(self):
        self.save('before')
        (self.root / 'bad.xml').write_text('<bad/>')
        self.assertEqual(self.cli('record', str(self.root)).returncode, 2)
        self.assertEqual(self.report()['runs'], 1)
        self.assertEqual(self.cli('record', str(ROOT / 'examples'), '--window', '0').returncode, 2)
        self.assertEqual(self.report()['runs'], 1)

    def test_real_cli_and_report_formats(self):
        folder = ROOT / 'examples'
        for run in ('first', 'retry'):
            result = self.cli('record', '--run-id', run, '--revision', 'demo', str(folder / (run + '.xml')))
            self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(self.cli('report', '--format', 'json').stdout)
        self.assertEqual(data['new'], 2)
        self.assertIn('Test reliability', self.cli('report', '--format', 'html').stdout)
        self.assertIn('FlakeGuard', self.cli('report').stdout)

    def test_missing_history_reports_error(self):
        self.assertEqual(self.cli('report').returncode, 2)
