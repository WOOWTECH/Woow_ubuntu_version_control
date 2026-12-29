#!/usr/bin/env python3
"""Stand-ins for the two loopback backends a Pi Web gateway talks to (CI only).

  standins.py cockpit <cookie-file>   127.0.0.1:9090: GET /cockpit/login is 200 only for the cookie in <cookie-file>
  standins.py pi                      127.0.0.1:30141: /api/web-auth says enabled, / is a small HTML page,
                                      /stream sends one byte a second for 300 s (holds a connection open)
"""
import http.server
import json
import sys
import time


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        sys.stderr.write('%s %s\n' % (ROLE, fmt % args))

    def reply(self, code, body, ctype='text/plain; charset=utf-8'):
        data = body.encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(data)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if ROLE == 'cockpit':
            if self.path.startswith('/cockpit/login'):
                cookie = self.headers.get('Cookie', '')
                self.reply(200 if cookie == 'cockpit=' + COOKIE else 401, 'login')
            else:
                self.reply(200, 'cockpit stand-in')
            return
        if self.path == '/api/web-auth':
            self.reply(200, json.dumps({'enabled': True}), 'application/json')
        elif self.path == '/stream':
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            for _ in range(300):
                try:
                    self.wfile.write(b':\n')
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(1)
        else:
            self.reply(200, '<html><head><title>pi</title></head><body>pi stand-in</body></html>', 'text/html; charset=utf-8')


ROLE = sys.argv[1]
COOKIE = open(sys.argv[2]).read().strip() if ROLE == 'cockpit' else ''
PORT = {'cockpit': 9090, 'pi': 30141}[ROLE]
http.server.ThreadingHTTPServer(('127.0.0.1', PORT), Handler).serve_forever()
