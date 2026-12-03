import base64
import ctypes as ct
import json
import sys
import tempfile
from ctypes import wintypes
from dataclasses import asdict
from pathlib import Path

from playback import OutputDevice


def preferences_path():
    entry_point = sys.executable if getattr(sys, 'frozen', False) else __file__
    return Path(entry_point).resolve().parent / 'data' / 'preferences.json'


def load_preferences(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


class Blob(ct.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ct.POINTER(ct.c_char))]


def protect(data, *, encrypt):
    if sys.platform != 'win32':
        raise OSError('Remembering the key requires Windows DPAPI.')
    crypt = ct.WinDLL('crypt32', use_last_error=True)
    kernel = ct.WinDLL('kernel32', use_last_error=True)
    operation = crypt.CryptProtectData if encrypt else crypt.CryptUnprotectData
    operation.argtypes = [ct.POINTER(Blob), ct.c_void_p, ct.c_void_p, ct.c_void_p,
                          ct.c_void_p, wintypes.DWORD, ct.POINTER(Blob)]
    operation.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ct.c_void_p]
    kernel.LocalFree.restype = ct.c_void_p
    buffer = ct.create_string_buffer(data)
    source = Blob(len(data), ct.cast(buffer, ct.POINTER(ct.c_char)))
    result = Blob()
    if not operation(ct.byref(source), None, None, None, None, 1, ct.byref(result)):
        raise ct.WinError(ct.get_last_error())
    try:
        return ct.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


def load_management_key(preferences):
    saved = preferences.get('protected_management_key')
    if isinstance(saved, str):
        try:
            return protect(base64.b64decode(saved, validate=True), encrypt=False).decode('ascii')
        except (OSError, ValueError):
            pass
    return ''


def save_connection(path, url, ca_file, key):
    values = {'management_url': url, 'ca_file': ca_file}
    if sys.platform == 'win32':
        values['protected_management_key'] = base64.b64encode(protect(key.encode('ascii'), encrypt=True)).decode('ascii')
    save_preferences(path, **values)


def load_output(path):
    output = load_preferences(path).get('preview_output')
    if (isinstance(output, dict) and isinstance(output.get('backend'), str)
            and isinstance(output.get('name'), str) and type(output.get('occurrence')) is int
            and output['occurrence'] >= 0):
        return OutputDevice(output['backend'], output['name'], output['occurrence'])
    return None


def save_output(path, output):
    save_preferences(path, preview_output=asdict(output) if output else None)


def save_preferences(path, **values):
    data = {**load_preferences(path), **values}
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
