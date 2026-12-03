import io
import json
import ssl
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener
from zipfile import ZipFile

MAX_AUDIO = 20 * 1024 * 1024
MAX_ARCHIVE = MAX_AUDIO + 128 * 1024


def management_base(url):
    base = url.strip().rstrip('/')
    return base if base.endswith('/admin/v1') else base + '/admin/v1'


def read_file(path, maximum):
    with path.open('rb') as file:
        data = file.read(maximum + 1)
    if not 0 < len(data) <= maximum:
        raise ValueError(f'Unsupported file size: {path.name}')
    return data


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class ManagementClient:
    def __init__(self, base_url, key, *, ca_file=None):
        origin = urlsplit(base_url)
        if (origin.scheme not in ('http', 'https') or not origin.hostname or origin.username is not None
                or origin.query or origin.fragment):
            raise ValueError('Enter an HTTP or HTTPS management URL without a query or credentials.')
        if not 1 <= len(key) <= 512 or any(not 33 <= ord(c) <= 126 for c in key):
            raise ValueError('Enter a valid management Bearer key.')
        self.base_url = management_base(base_url)
        self.host = origin.hostname
        self.key = key
        handlers = [ProxyHandler({}), NoRedirect()]
        if origin.scheme == 'https':
            context = ssl.create_default_context()
            if ca_file:
                context.load_verify_locations(cafile=ca_file)
            handlers.append(HTTPSHandler(context=context))
        self.opener = build_opener(*handlers)

    def request(self, route, method='GET', data=None, *, content_type='application/json', timeout=180):
        headers = {'Authorization': f'Bearer {self.key}', 'Content-Type': content_type}
        req = Request(self.base_url + route, data=data, headers=headers, method=method)
        try:
            return self.opener.open(req, timeout=timeout)
        except HTTPError as error:
            with error:
                try:
                    message = json.load(error)['error']['message']
                except (ValueError, KeyError, TypeError):
                    message = error.reason
            raise RuntimeError(f'HTTP {error.code}: {message}') from None

    def json(self, route, method='GET', data=None, *, content_type='application/json', timeout=180):
        with self.request(route, method, data, content_type=content_type, timeout=timeout) as response:
            return json.load(response)

    def state(self):
        return self.json('/state', timeout=2)

    def log_tail(self, channel):
        return self.json(f'/logs/{channel}', timeout=5)['text']

    def download_model(self, model):
        body = json.dumps({'model': model}).encode()
        return self.json('/models/download', 'POST', body, timeout=5)

    def cancel_request(self, number):
        self.json(f'/queue/{number}', 'DELETE', timeout=5)

    def voices(self):
        return self.json('/voices')['voices']

    def refresh_voices(self):
        self.json('/voices/refresh', 'POST', b'')

    def delete_voice(self, voice_id):
        self.json(f'/voices/{voice_id}', 'DELETE')

    def settings(self, settings, key):
        self.json('/settings', 'PUT', json.dumps({**settings, 'key': key}).encode())

    def import_voice(self, path):
        if path.is_dir():
            manifest = read_file(path / 'voice.json', 64 * 1024)
            metadata = json.loads(manifest.decode('utf-8-sig'))
            extension = metadata.get('Extension') if isinstance(metadata, dict) else None
            audio = b''
            if (isinstance(extension, str) and extension.startswith('.')
                    and extension[1:].isascii() and extension[1:].isalnum()):
                sample = path / ('sample' + extension)
                if not sample.is_file():
                    sample = path / ('sample' + extension.lower())
                if sample.is_file():
                    audio = read_file(sample, MAX_AUDIO)
            output = io.BytesIO()
            with ZipFile(output, 'w') as archive:
                archive.writestr('voice.json', manifest)
                archive.writestr('audio', audio)
            data = output.getvalue()
        else:
            data = read_file(path, MAX_ARCHIVE)
        return self.json('/voices', 'POST', data, content_type='application/zip')['voice_id']

    def edit_transcript(self, voice_id, text):
        body = json.dumps({'transcript': text}, ensure_ascii=False).encode('utf-8')
        return self.json(f'/voices/{voice_id}/transcript', 'PUT', body)['voice_id']

    def reload_voice(self, voice_id):
        return self.json(f'/voices/{voice_id}/reload', 'POST', b'')['voice_id']

    def replace_reference(self, voice_id, path):
        return self.json(f'/voices/{voice_id}/reference', 'PUT', read_file(path, MAX_AUDIO),
                         content_type='application/octet-stream')['voice_id']

    def preview(self, model, voice, text, language, instruct=None):
        body = {'model': model, 'voice': voice, 'input': text, 'language': language, 'response_format': 'pcm'}
        if instruct:
            body['instruct'] = instruct
        return self.request('/speech', 'POST', json.dumps(body).encode())

    def shutdown(self):
        self.json('/shutdown', 'POST', b'', timeout=2)
