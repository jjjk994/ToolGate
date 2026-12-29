"""Start one local operator console. No real account, model, or external file tools."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import webbrowser
from gate import Gate


class Console(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, status, data, mime='application/json'):
        if mime == 'application/json':
            data = json.dumps(data, ensure_ascii=True)
        payload = data.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; "
                         f"script-src 'nonce-{self.server.nonce}'; connect-src 'self'; "
                         "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.headers.get('Host') != self.server.host:
            return self.respond(403, {})
        if self.path != '/':
            return self.respond(404, {})
        self.respond(200, self.server.html, 'text/html')

    def do_POST(self):
        if (self.headers.get('Host') != self.server.host
                or self.headers.get('Origin') != 'http://' + self.server.host
                or self.headers.get('X-Console') != self.server.key):
            return self.respond(403, {})
        if self.path != '/api':
            return self.respond(404, {})
        if self.headers.get_content_type() != 'application/json':
            return self.respond(415, {})
        try:
            size = int(self.headers.get('Content-Length', 0))
            if not 0 < size <= 8192:
                return self.respond(413, {})
            body = json.loads(self.rfile.read(size).decode('utf-8'))
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self.respond(400, {})
        gate = self.server.gate
        with gate.lock:
            if set(body) == {'call'}:
                result = gate.submit(body['call'])
            elif set(body) == {'ref', 'approve'}:
                result = gate.review(body['ref'], body['approve'])
            elif body == {'action': 'state'}:
                result = None
            else:
                return self.respond(400, {})
            state = gate.snapshot()
        self.respond(200, dict(result=result, **state))


def create_server(port=0):
    template = Path(__file__).with_name('console.html').read_text(encoding='utf-8')
    server = ThreadingHTTPServer(('127.0.0.1', port), Console)
    server.host = f'127.0.0.1:{server.server_port}'
    server.key = secrets.token_hex(24)
    server.nonce = secrets.token_hex(12)
    server.gate = Gate()
    server.html = template.replace('__KEY__', server.key).replace('__NONCE__', server.nonce)
    return server


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--no-open', action='store_true')
    parser.add_argument('--port', type=int, default=0)
    args = parser.parse_args()
    with create_server(args.port) as server:
        url = 'http://' + server.host + '/'
        print('ToolGate  ', url, '\nCtrl+C 结束演示并清除内存中的数据。', flush=True)
        if not args.no_open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
