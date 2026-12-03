import argparse
import os
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from desktop_preferences import load_management_key, load_preferences, preferences_path, save_connection
from management_client import ManagementClient, management_base
from protocol import APP_NAME
from text_editing import enable_clipboard
from window import Window, background_call


class ConnectionScreen:
    def __init__(self, root, *, connect=None, ca_file=None):
        self.root = root
        self.preferences = preferences_path()
        saved = load_preferences(self.preferences)
        origin = saved.get('management_url')
        certificate = saved.get('ca_file')
        self.remembered_url = management_base(origin) if isinstance(origin, str) else None
        self.remembered_key = load_management_key(saved) if self.remembered_url else ''
        self.url = tk.StringVar(value=connect or (origin if isinstance(origin, str) else 'http://127.0.0.1:8881'))
        self.ca_file = tk.StringVar(value=ca_file or (certificate if isinstance(certificate, str) else ''))
        self.key = tk.StringVar(value=os.environ.get('QWEN3_TTS_ADMIN_KEY', ''))
        self.notice = tk.StringVar()
        self.future = None
        self.show()
        key_file = os.environ.get('QWEN3_TTS_ADMIN_KEY_FILE')
        if key_file and not self.key.get():
            self.load_key(Path(key_file))
        if not self.key.get():
            self.sync_remembered_key()
        self.url.trace_add('write', self.sync_remembered_key)
        if connect and self.key.get():
            self.connect()

    def sync_remembered_key(self, *_):
        if management_base(self.url.get()) == self.remembered_url:
            if not self.key.get():
                self.key.set(self.remembered_key)
        elif self.remembered_key and self.key.get() == self.remembered_key:
            self.key.set('')

    def show(self):
        self.root.title(APP_NAME)
        self.root.minsize(475, 290)
        self.root.geometry('570x315')
        self.root.protocol('WM_DELETE_WINDOW', self.root.destroy)
        self.notice.set('')
        self.frame = ttk.Frame(self.root, padding=22)
        self.frame.pack(fill='both', expand=True)
        self.frame.columnconfigure(0, weight=1)
        ttk.Label(self.frame, text='Connect to the core', font=('TkDefaultFont', 12, 'bold')).grid(row=0, column=0, sticky='w')
        ttk.Label(self.frame, text='Management URL').grid(row=1, column=0, sticky='w', pady=(12, 0))
        url_entry = enable_clipboard(ttk.Entry(self.frame, textvariable=self.url))
        url_entry.grid(row=2, column=0, columnspan=2, sticky='ew')
        ttk.Label(self.frame, text='Management Bearer key').grid(row=3, column=0, sticky='w', pady=(10, 0))
        key_entry = enable_clipboard(ttk.Entry(self.frame, textvariable=self.key, show='•'))
        key_entry.grid(row=4, column=0, sticky='ew')
        ttk.Button(self.frame, text='Load key file…', command=self.browse_key).grid(row=4, column=1, padx=(8, 0), sticky='ew')
        ttk.Label(self.frame, text='Trusted CA certificate (optional)').grid(row=5, column=0, sticky='w', pady=(10, 0))
        enable_clipboard(ttk.Entry(self.frame, textvariable=self.ca_file)).grid(row=6, column=0, sticky='ew')
        ttk.Button(self.frame, text='Browse…', command=self.browse_ca).grid(row=6, column=1, padx=(8, 0), sticky='ew')
        ttk.Label(self.frame, textvariable=self.notice, wraplength=410).grid(row=7, column=0, sticky='w', pady=(14, 0))
        self.connect_button = ttk.Button(self.frame, text='Connect', command=self.connect)
        self.connect_button.grid(row=7, column=1, pady=(14, 0), sticky='e')
        url_entry.bind('<Return>', self.connect)
        key_entry.bind('<Return>', self.connect)
        key_entry.focus_set()

    def browse_key(self):
        path = filedialog.askopenfilename(parent=self.root, title='Open management key file')
        if path:
            self.load_key(Path(path))

    def load_key(self, path):
        try:
            self.key.set(path.read_text(encoding='utf-8-sig').strip())
        except (OSError, ValueError) as error:
            self.notice.set(str(error))

    def browse_ca(self):
        path = filedialog.askopenfilename(parent=self.root, title='Open CA certificate')
        if path:
            self.ca_file.set(path)

    def connect(self, _event=None):
        if self.future is not None:
            return
        self.connect_button.configure(state='disabled')
        self.notice.set('Connecting…')
        url, key, ca_file = self.url.get().strip(), self.key.get().strip(), self.ca_file.get().strip()
        self.future = background_call(self.open, url, key, ca_file)
        self.root.after(40, self.finish_connection)

    @staticmethod
    def open(url, key, ca_file):
        client = ManagementClient(url, key, ca_file=ca_file or None)
        state = client.state()
        fields = {'engine', 'settings', 'public_key', 'settings_error', 'editable',
                  'voices', 'jobs', 'queue_limit', 'network_hosts'}
        if not isinstance(state, dict) or not fields.issubset(state):
            raise ValueError('This URL did not return Qwen3 TTS Agent management state.')
        return client, state, url, ca_file

    def finish_connection(self):
        if not self.future.done():
            self.root.after(40, self.finish_connection)
            return
        try:
            client, state, url, ca_file = self.future.result()
        except (OSError, ValueError, RuntimeError) as error:
            self.notice.set(str(error))
            self.connect_button.configure(state='normal')
        else:
            save_error = None
            try:
                save_connection(self.preferences, url, ca_file, client.key)
            except OSError as error:
                save_error = f'Could not save the connection locally: {error}'
            self.remembered_url = management_base(url)
            self.remembered_key = client.key
            self.sync_remembered_key()
            self.frame.destroy()
            window = Window(client, state, root=self.root, on_disconnect=self.show, preferences=self.preferences)
            if save_error:
                window.notice.set(save_error)
        finally:
            self.future = None


def main():
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument('--connect', help='HTTP or HTTPS URL of a running management API')
    parser.add_argument('--ca-file', help='additional trusted PEM CA certificate for HTTPS')
    args = parser.parse_args()
    root = tk.Tk()
    ConnectionScreen(root, connect=args.connect, ca_file=args.ca_file)
    root.mainloop()


if __name__ == '__main__':
    main()
