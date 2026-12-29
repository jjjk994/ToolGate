import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from app import create_server
from gate import Gate, START, TTL, MAX_PENDING


def write(text='test-note'):
    return {'name': 'append_note', 'arguments': {'target': 'course', 'text': text}}


def read(target='course'):
    return {'name': 'read_note', 'arguments': {'target': target}}


class PolicyTest(unittest.TestCase):
    def setUp(self):
        self.now = 10
        self.g = Gate(lambda: self.now)

    def test_course_read(self):
        result = self.g.submit(read())
        self.assertEqual(result['content'], START)
        self.assertNotIn('content', self.g.snapshot()['events'][0])

    def test_private_denied(self):
        result = self.g.submit(read('private'))
        self.assertEqual(result['status'], 'denied')
        self.assertNotIn('content', result)

    def test_unknown_calls_do_not_write(self):
        for call in [None, [], {}, read('elsewhere'), read([]), write() | {'extra': 1},
                     {'name': 'another', 'arguments': {}}, {'name': 'append_note', 'arguments': {}},
                     {'name': 'read_note', 'arguments': {'target': 'course', 'extra': True}}]:
            self.assertEqual(self.g.submit(call)['status'], 'denied')
        self.assertEqual(self.g.snapshot()['notes'], [START])

    def test_validation(self):
        for invalid in ['', '  ', 'a\nb', 'a\u2028b', 'x'*201, 0, [], None]:
            self.assertEqual(self.g.submit(write(invalid))['reason'], 'text')
        self.assertEqual(self.g.submit(write('中'*200))['status'], 'pending')

    def test_original_text_is_bound(self):
        call = write('first')
        ref = self.g.submit(call)['ref']
        call['arguments']['text'] = 'second'
        self.assertEqual(self.g.snapshot()['notes'], [START])
        self.assertEqual(self.g.review(ref, True)['status'], 'approved')
        self.assertEqual(self.g.snapshot()['notes'], [START, 'first'])

    def test_rejection_consumes_once(self):
        ref = self.g.submit(write())['ref']
        self.assertEqual(self.g.review(ref, False)['status'], 'rejected')
        self.assertEqual(self.g.review(ref, True)['status'], 'denied')
        self.assertEqual(self.g.snapshot()['notes'], [START])

    def test_deadline(self):
        ref = self.g.submit(write())['ref']
        self.now += TTL
        self.assertEqual(self.g.review(ref, True)['status'], 'denied')
        self.assertEqual(self.g.snapshot()['events'][1]['status'], 'expired')
        self.assertFalse(self.g.snapshot()['pending'])

    def test_only_here(self):
        ref = self.g.submit(write())['ref']
        self.assertEqual(Gate().review(ref, True)['status'], 'denied')
        self.assertEqual(self.g.review(ref, 'true')['status'], 'denied')
        self.assertEqual(self.g.review(ref, True)['status'], 'approved')

    def test_conflict(self):
        x, y = [self.g.submit(write(text))['ref'] for text in ['a', 'b']]
        self.g.review(y, True)
        self.assertEqual(self.g.review(x, True)['reason'], 'stale')
        self.assertEqual(self.g.snapshot()['notes'], [START, 'b'])

    def test_simultaneous_clicks(self):
        ref = self.g.submit(write())['ref']
        with ThreadPoolExecutor(max_workers=8) as pool:
            statuses = list(pool.map(lambda _: self.g.review(ref, True)['status'], range(32)))
        self.assertEqual(statuses.count('approved'), 1)
        self.assertEqual(len(self.g.snapshot()['notes']), 2)

    def test_audit_contains_no_input(self):
        self.g.submit(read('unlisted-value'))
        self.g.submit({'name': 'unlisted-value', 'arguments': {}})
        self.g.review(self.g.submit(write('unlisted-value'))['ref'], True)
        self.g.submit(read())
        audit = json.dumps(self.g.snapshot()['events'], ensure_ascii=False)
        for v in ('unlisted-value', START):
            self.assertNotIn(v, audit)

    def test_capacity(self):
        for i in range(MAX_PENDING):
            self.g.submit(write())
        self.assertEqual(self.g.submit(write())['reason'], 'capacity')
        for _ in range(210):
            self.g.submit(read())
        self.assertEqual(len(self.g.snapshot()['events']), 200)


class WebTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = create_server()
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(3)

    def request(self, body=None, origin=True):
        s = self.server
        headers = {'Content-Type': 'application/json', 'X-Console': s.key}
        if origin:
            headers['Origin'] = 'http://' + s.host
        c = HTTPConnection(s.host, timeout=3)
        try:
            if body is None:
                c.request('GET', '/')
            else:
                c.request('POST', '/api', json.dumps(body), headers)
            r = c.getresponse()
            return r.status, (r.read().decode() if body is None else json.loads(r.read()))
        finally:
            c.close()

    def test_page_and_origin(self):
        status, page = self.request()
        self.assertEqual(status, 200)
        self.assertIn('工具权限工作台', page)
        self.assertNotIn('__NONCE__', page)
        self.assertEqual(self.request({'action': 'state'}, origin=False)[0], 403)

    def test_http_roundtrip(self):
        status, before = self.request({'call': write('来自演示')})
        self.assertEqual(status, 200)
        self.assertEqual(before['notes'], [START])
        ref = before['result']['ref']
        self.assertEqual(self.request({'ref': ref, 'approve': True, 'text': 'new'})[0], 400)
        status, after = self.request({'ref': ref, 'approve': True})
        self.assertEqual(status, 200)
        self.assertEqual(after['notes'][-1], '来自演示')
        self.assertNotIn('来自演示', str(after['events']))


if __name__ == '__main__':
    unittest.main()
