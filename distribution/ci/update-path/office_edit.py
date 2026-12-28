#!/usr/bin/env python3
"""Nextcloud Office in a real Chromium: open a new ODT, type, save, read the text back over WebDAV (CI harness).

  office_edit.py <label>

The same document and the same steps as the Nextcloud package's tests/office_browser.py, with two differences:
it waits up to 60 s for Collabora's word count of the document instead of reading it the moment the canvas
appears (the time is recorded; the count is not required), and it polls WebDAV up to 60 s for the saved text.
Prints one JSON object (on failure with the page and frame paths, no screenshot: the CI artifact keeps text only);
exit 0 when the typed text reached Nextcloud through Collabora's save.

CI only: it logs in as the Nextcloud admin with the password from this user's podman secret (never printed).
"""
import argparse
import base64
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path

from playwright.sync_api import sync_playwright

WORDS = '4 words, 30 characters'  # "Initial Podman Office document"
TYPED = ' Verified office save'


def public_url():
    env_file = Path.home() / '.config/nextcloud/nextcloud.env'
    if env_file.is_file():
        for line in env_file.read_text().splitlines():
            if line.startswith('NEXTCLOUD_PUBLIC_URL='):
                return line.partition('=')[2].strip().rstrip('/')
    return 'http://127.0.0.1:18081'


def admin_password():
    return subprocess.check_output(['podman', 'secret', 'inspect', '--showsecret', '--format', '{{.SecretData}}',
                                    'nextcloud-admin-password'], text=True).strip()


def make_odt():
    content = (b'<?xml version="1.0" encoding="UTF-8"?><office:document-content '
               b'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
               b'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.2"><office:body>'
               b'<office:text><text:p>Initial Podman Office document</text:p></office:text></office:body>'
               b'</office:document-content>')
    manifest = (b'<?xml version="1.0" encoding="UTF-8"?><manifest:manifest '
                b'xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">'
                b'<manifest:file-entry manifest:full-path="/" '
                b'manifest:media-type="application/vnd.oasis.opendocument.text"/>'
                b'<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
                b'</manifest:manifest>')
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as archive:
        archive.writestr('mimetype', 'application/vnd.oasis.opendocument.text', compress_type=zipfile.ZIP_STORED)
        archive.writestr('content.xml', content)
        archive.writestr('META-INF/manifest.xml', manifest)
    return out.getvalue()


class Dav:
    def __init__(self, base, user, password, name):
        self.url = f'{base}/remote.php/dav/files/{user}/{name}'
        self.auth = 'Basic ' + base64.b64encode(f'{user}:{password}'.encode()).decode()

    def call(self, method, data=None):
        headers = {'Authorization': self.auth, 'Content-Type': 'application/vnd.oasis.opendocument.text'}
        request = urllib.request.Request(self.url, data=data, method=method, headers=headers)
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read()

    def content_xml(self):
        _, body = self.call('GET')
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            return archive.read('content.xml').decode('utf-8', 'replace')


def hidden(locator, timeout):
    try:
        locator.wait_for(state='hidden', timeout=timeout)
        return True
    except Exception:
        return False


def close_welcome(page, frame):
    """Collabora's first-run welcome overlay (a new browser profile always gets it): how it was closed."""
    overlay = frame.locator('.iframe-welcome-wrap')
    welcome = next((f for f in page.frames if '/welcome/welcome.html' in f.url), None)
    if welcome is not None:
        close = welcome.locator('#welcome-close')
        try:
            close.wait_for(state='visible', timeout=15000)
            close.click()
            if hidden(overlay, 10000):
                return 'closed with its close button'
        except Exception:
            pass
        try:
            close.dispatch_event('click')
            if hidden(overlay, 5000):
                return 'closed with a click event on its close button (the button never became visible)'
        except Exception:
            pass
    page.keyboard.press('Escape')
    if hidden(overlay, 5000):
        return 'closed with Escape'
    frame.evaluate("document.querySelectorAll('.iframe-welcome-wrap').forEach(function (e) { e.remove(); })")
    return 'removed by the test (it could not be closed)'


def run(label):
    base, user, password = public_url(), 'admin', admin_password()
    dav = Dav(base, user, password, f'ci-office-{label}-{uuid.uuid4().hex[:10]}.odt')
    result = {'label': label, 'editor_opened': False, 'canvas_visible': False, 'word_count_seen_after_s': None,
              'word_count_texts': [], 'saved': False, 'save_seen_after_s': None, 'error': ''}
    status, _ = dav.call('PUT', make_odt())
    result['put'] = status
    page = None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={'width': 1440, 'height': 900}, locale='en-US')
            page = context.new_page()
            try:
                page.goto(base + '/login', wait_until='domcontentloaded', timeout=30000)
                page.locator('#user').fill(user)
                page.locator('#password').fill(password)
                page.locator('button[type=submit]').click()
                page.wait_for_url('**/apps/dashboard/**', timeout=60000)
                page.goto(base + '/apps/files/', wait_until='domcontentloaded', timeout=30000)
                name = dav.url.rsplit('/', 1)[1]
                entry = page.get_by_text(name, exact=True)
                entry.wait_for(state='visible', timeout=30000)
                entry.dblclick()
                frame, deadline = None, time.monotonic() + 90
                while time.monotonic() < deadline and frame is None:
                    frame = next((f for f in page.frames if '/cool.html?' in f.url), None)
                    if frame is None:
                        if page.get_by_text('Document loading failed', exact=True).count():
                            raise AssertionError('Nextcloud reported that Collabora could not load the document')
                        page.wait_for_timeout(1000)
                if frame is None:
                    raise AssertionError('the Collabora editor did not open within 90 s')
                result['editor_opened'] = True
                frame.locator('#document-canvas').wait_for(state='visible', timeout=60000)
                result['canvas_visible'] = True
                started = time.monotonic()
                while time.monotonic() - started < 60:
                    text = frame.locator('body').inner_text()
                    if WORDS in text:
                        result['word_count_seen_after_s'] = round(time.monotonic() - started, 1)
                        break
                    page.wait_for_timeout(500)
                text = frame.locator('body').inner_text()
                result['word_count_texts'] = re.findall(r'\d+ words?, \d+ characters?', text)[:3]
                state = frame.locator('#StateWordCount')
                if state.count():
                    result['state_word_count'] = {'visible': state.first.is_visible(),
                                                  'text': (state.first.text_content() or '').strip()[:80]}
                if frame.locator('.iframe-welcome-wrap').is_visible():
                    result['welcome'] = close_welcome(page, frame)
                frame.locator('#document-canvas').click(position={'x': 350, 'y': 150})
                page.keyboard.press('Control+End')
                page.keyboard.type(TYPED)
                page.keyboard.press('Control+s')
                started = time.monotonic()
                while time.monotonic() - started < 60:
                    page.wait_for_timeout(2000)
                    if TYPED.strip() in dav.content_xml():
                        result['saved'] = True
                        result['save_seen_after_s'] = round(time.monotonic() - started, 1)
                        break
                if not result['saved']:
                    raise AssertionError('the typed text did not reach Nextcloud within 60 s of saving')
            except Exception as error:  # recorded in the JSON result with where the page was
                result['error'] = f'{type(error).__name__}: {str(error)[:300]}'
                try:
                    result['page_path'] = urllib.parse.urlsplit(page.url).path
                    result['frame_paths'] = [urllib.parse.urlsplit(f.url).path for f in page.frames][:8]
                except Exception:
                    pass
            finally:
                browser.close()
    finally:
        try:
            result['delete'] = dav.call('DELETE')[0]
        except urllib.error.HTTPError as error:
            result['delete'] = error.code
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('label')
    args = parser.parse_args(argv)
    try:
        result = run(args.label)
    except Exception as error:
        result = {'label': args.label, 'saved': False, 'error': f'{type(error).__name__}: {str(error)[:300]}'}
    print(json.dumps(result, sort_keys=True))
    return 0 if result.get('saved') else 1


if __name__ == '__main__':
    sys.exit(main())
