import json
import threading
import tkinter as tk
from concurrent.futures import Future, ThreadPoolExecutor
from http.client import IncompleteRead
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from secrets import token_urlsafe

from desktop_preferences import load_output, preferences_path, save_output
from playback import Playback, output_devices
from protocol import APP_NAME, DEFAULT_TEXT, LANGUAGE_NAMES
from text_editing import enable_clipboard


def background_call(method, *args):
    future = Future()

    def work():
        try:
            future.set_result(method(*args))
        except Exception as error:
            future.set_exception(error)

    threading.Thread(target=work, daemon=True).start()
    return future


def format_mib(value):
    return 'Unavailable' if value is None else f'{value:,.1f} MiB'


def format_percent(value):
    return 'Unavailable' if value is None else f'{value:.1f}%'


class Window:
    def __init__(self, client, state, *, preferences=None, root=None, on_disconnect=None):
        self.client = client
        self.state = state
        self.preferences = preferences if preferences is not None else preferences_path()
        self.preview_output = load_output(self.preferences)
        self.monitor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='status')
        self.poll = None
        self.pending_selection = None
        self.root = root if root is not None else tk.Tk()
        self.on_disconnect = on_disconnect
        self.root.title(APP_NAME)
        self.root.geometry('960x720')
        self.root.minsize(720, 600)
        self.model = tk.StringVar()
        self.api_state = tk.StringVar()
        self.notice = tk.StringVar()
        self.metadata = tk.StringVar()
        self.language = tk.StringVar(value='auto')
        self.current_id = None
        self.last_records = None
        self.closing = False
        self.operation = None
        self.queue_operation = None
        self.log_request = None
        self.root.protocol('WM_DELETE_WINDOW', self.close)

        outer = ttk.Frame(self.root, padding=16)
        self.container = outer
        outer.pack(fill='both', expand=True)
        heading = ttk.Frame(outer)
        heading.pack(fill='x', pady=(0, 10))
        heading.columnconfigure(0, weight=1)
        ttk.Label(heading, text=str(getattr(client, 'base_url', ''))).grid(row=0, column=0, sticky='w', pady=(0, 4))
        ttk.Label(heading, textvariable=self.model, wraplength=570, justify='left').grid(row=1, column=0, sticky='w')
        ttk.Label(heading, textvariable=self.api_state, wraplength=570).grid(row=2, column=0, sticky='w', pady=(3, 0))
        if self.on_disconnect is not None:
            ttk.Button(heading, text='Disconnect', command=self.disconnect).grid(row=0, column=1, sticky='ne')
        tabs = ttk.Notebook(outer)
        tabs.pack(fill='both', expand=True)
        voice_tab = ttk.Frame(tabs, padding=12)
        api_tab = ttk.Frame(tabs, padding=12)
        queue_tab = ttk.Frame(tabs, padding=12)
        monitoring_tab = ttk.Frame(tabs, padding=12)
        tabs.add(voice_tab, text='Voices')
        tabs.add(api_tab, text='API')
        tabs.add(queue_tab, text='Queue')
        tabs.add(monitoring_tab, text='Monitoring')
        self.build_voices(voice_tab)
        self.build_api(api_tab)
        self.build_queue(queue_tab)
        self.build_monitoring(monitoring_tab)
        tabs.bind('<<NotebookTabChanged>>', lambda _event: self.load_log() if tabs.select() == str(monitoring_tab) else None)
        ttk.Label(outer, textvariable=self.notice, wraplength=680).pack(anchor='w', pady=(8, 0))
        self.refresh()

    def build_voices(self, tab):
        tab.columnconfigure(0, weight=2, minsize=250)
        tab.columnconfigure(1, weight=3, minsize=350)
        tab.rowconfigure(0, weight=1)
        catalog = ttk.LabelFrame(tab, text='Voice library', padding=10)
        catalog.grid(row=0, column=0, sticky='nsew', padx=(0, 10))
        actions = ttk.Frame(catalog)
        actions.pack(fill='x', pady=(0, 8))
        self.import_button = ttk.Menubutton(actions, text='Import…')
        menu = tk.Menu(self.import_button, tearoff=False)
        menu.add_command(label='Forge archive (.q3fv)', command=self.import_archive)
        menu.add_command(label='Forge folder', command=self.import_folder)
        self.import_button.configure(menu=menu)
        self.import_button.pack(side='left')
        self.refresh_button = ttk.Button(actions, text='Refresh voices', command=self.refresh_voice_catalog)
        self.refresh_button.pack(side='left', padx=(6, 0))
        scroll = ttk.Scrollbar(catalog, orient='vertical')
        self.tree = ttk.Treeview(catalog, columns=('name', 'status', 'api'), show='headings',
                                 yscrollcommand=scroll.set, selectmode='browse')
        for column, title, width, minimum in [('name', 'Name', 125, 68), ('status', 'Profile', 92, 63),
                                             ('api', 'API', 36, 36)]:
            self.tree.heading(column, text=title)
            self.tree.column(column, width=width, minwidth=minimum, stretch=column != 'api')
        scroll.configure(command=self.tree.yview)
        scroll.pack(side='right', fill='y')
        self.tree.pack(side='left', fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', self.select)

        details = ttk.Frame(tab)
        details.grid(row=0, column=1, sticky='nsew')
        editor = ttk.LabelFrame(details, text='Selected voice', padding=10)
        editor.pack(fill='x', pady=(0, 10))
        ttk.Label(editor, textvariable=self.metadata, wraplength=330).pack(anchor='w', pady=(0, 5))
        self.metadata.set('Select a voice from the library.')
        ttk.Label(editor, text='Reference transcript').pack(anchor='w')
        self.transcript = enable_clipboard(tk.Text(editor, height=3, width=1, wrap='word'))
        self.transcript.pack(fill='x')
        buttons = ttk.Frame(editor)
        buttons.pack(fill='x', pady=(6, 0))
        self.voice_buttons = []
        for label, command in (('Save transcript', self.save_transcript), ('Replace audio', self.replace_reference),
                               ('Reload', self.reload_voice), ('Delete', self.delete_voice)):
            button = ttk.Button(buttons, text=label, command=command, width=len(label) + 1)
            button.pack(side='right' if command == self.delete_voice else 'left', padx=(0, 3))
            self.voice_buttons.append(button)

        preview = ttk.LabelFrame(details, text='Preview', padding=10)
        preview.pack(fill='both', expand=True)
        options = ttk.Frame(preview)
        options.pack(fill='x', pady=(0, 6))
        options.columnconfigure(1, weight=1)
        ttk.Label(options, text='Speech language').grid(row=0, column=0, sticky='w', padx=(0, 8))
        language = enable_clipboard(ttk.Combobox(options, textvariable=self.language, state='readonly', width=16,
                                                 values=[f'{code} · {name}' for code, name in LANGUAGE_NAMES.items()]))
        language.grid(row=0, column=1, sticky='w')
        self.language.set('auto · Auto')
        ttk.Label(options, text='Preview output').grid(row=1, column=0, sticky='w', padx=(0, 8), pady=(4, 0))
        self.output_label = tk.StringVar()
        self.output_list = enable_clipboard(ttk.Combobox(options, textvariable=self.output_label, state='readonly',
                                                        width=16, postcommand=self.refresh_outputs))
        self.output_list.grid(row=1, column=1, sticky='ew', pady=(4, 0))
        self.output_list.bind('<<ComboboxSelected>>', self.select_output)
        self.refresh_outputs()
        self.preview_mode = tk.StringVar(value='Library voice')
        self.speaker = tk.StringVar()
        self.instructions = tk.StringVar()
        ttk.Label(options, text='Voice source').grid(row=2, column=0, sticky='w', pady=(4, 0))
        mode = enable_clipboard(ttk.Combobox(options, textvariable=self.preview_mode, width=16, state='readonly',
                                            values=('Library voice', 'CustomVoice', 'VoiceDesign')))
        mode.grid(row=2, column=1, sticky='w', pady=(4, 0))
        mode.bind('<<ComboboxSelected>>', self.update_voice_actions)
        self.speaker_label = ttk.Label(options, text='Speaker preset')
        self.speaker_label.grid(row=3, column=0, sticky='w', pady=(4, 0))
        self.speakers = enable_clipboard(ttk.Combobox(options, textvariable=self.speaker, width=16, state='readonly'))
        self.speakers.grid(row=3, column=1, sticky='w', pady=(4, 0))
        self.instruction_label = ttk.Label(options, text='Voice description')
        self.instruction_label.grid(row=4, column=0, sticky='w', pady=(4, 0))
        self.instruction_entry = enable_clipboard(ttk.Entry(options, textvariable=self.instructions))
        self.instruction_entry.grid(row=4, column=1, sticky='ew', pady=(4, 0))
        self.model_hint = tk.StringVar()
        ttk.Label(options, textvariable=self.model_hint, wraplength=265).grid(row=5, column=0, columnspan=2, sticky='w')
        ttk.Label(preview, text='Preview text').pack(anchor='w')
        self.preview_button = ttk.Button(preview, text='Play preview', command=self.play)
        self.preview_button.pack(side='bottom', anchor='w', pady=(5, 0))
        self.speech = enable_clipboard(tk.Text(preview, height=3, width=1, wrap='word'))
        self.speech.pack(fill='both', expand=True)
        self.speech.insert('1.0', DEFAULT_TEXT)
        self.update_voice_actions()

    def build_api(self, tab):
        data = self.state['settings']
        editable = 'normal' if self.state['editable'] else 'disabled'
        text_state = 'normal' if self.state['editable'] else 'readonly'
        self.enabled = tk.BooleanVar(value=data['enabled'])
        self.host = tk.StringVar(value=data['host'])
        self.port = tk.StringVar(value=str(data['port']))
        self.key = tk.StringVar(value=self.state['public_key'])
        self.url = tk.StringVar()
        self.address_hint = tk.StringVar()
        ttk.Checkbutton(tab, text='Enable public API', variable=self.enabled, state=editable).pack(anchor='w')
        for label, value in [('This computer only', '127.0.0.1'), ('All interfaces', '0.0.0.0')]:
            ttk.Radiobutton(tab, text=label, variable=self.host, value=value, state=editable).pack(anchor='w')
        ttk.Label(tab, text='Port').pack(anchor='w', pady=(12, 0))
        enable_clipboard(ttk.Entry(tab, textvariable=self.port, width=10, state=text_state)).pack(anchor='w')
        ttk.Label(tab, text='Bearer key').pack(anchor='w', pady=(12, 0))
        enable_clipboard(ttk.Entry(tab, textvariable=self.key, width=50, show='•', state=text_state)).pack(anchor='w')
        actions = ttk.Frame(tab)
        actions.pack(anchor='w', pady=8)
        ttk.Button(actions, text='Generate key', command=lambda: self.key.set(token_urlsafe(32)), state=editable).pack(side='left')
        ttk.Button(actions, text='Copy key', command=lambda: self.copy(self.key.get())).pack(side='left', padx=6)
        ttk.Button(actions, text='Apply', command=self.apply_api, state=editable).pack(side='left')
        ttk.Label(tab, text='Public API base URL').pack(anchor='w', pady=(12, 0))
        self.url_list = enable_clipboard(ttk.Combobox(tab, textvariable=self.url, state='readonly', width=48))
        self.url_list.pack(anchor='w')
        ttk.Label(tab, textvariable=self.address_hint, wraplength=620).pack(anchor='w', pady=(4, 0))
        links = ttk.Frame(tab)
        links.pack(anchor='w', pady=8)
        self.copy_address = ttk.Button(links, text='Copy base URL', command=lambda: self.copy(self.base_url()))
        self.copy_address.pack(side='left')
        self.copy_speech = ttk.Button(links, text='Copy speech URL',
                                      command=lambda: self.copy(self.base_url() + '/audio/speech'))
        self.copy_speech.pack(side='left', padx=6)
        self.copy_sdk = ttk.Button(links, text='Copy OpenAI SDK example', command=self.copy_example)
        self.copy_sdk.pack(side='left', padx=6)
        self.address_traces = [(field, field.trace_add('write', self.refresh_addresses))
                               for field in (self.host, self.port, self.enabled)]
        self.refresh_addresses()

    def refresh_addresses(self, *_):
        host = self.host.get()
        try:
            port = int(self.port.get())
        except ValueError:
            port = 0
        urls = []
        if 1 <= port <= 65535:
            remote_host = self.client.host if self.client.host not in ('127.0.0.1', 'localhost') else None
            hosts = ([remote_host] if remote_host else self.state['network_hosts']) if host == '0.0.0.0' else ['127.0.0.1']
            urls = [f'http://[{ip}]:{port}/v1' if ':' in ip else f'http://{ip}:{port}/v1' for ip in hosts]
            applied = self.state['settings']
            changed = (host, port, self.enabled.get()) != (applied['host'], applied['port'], applied['enabled'])
            if not urls:
                hint = 'No network IPv4 address found.'
            elif changed:
                hint = 'Preview. Click Apply to activate these settings.'
            else:
                hint = '' if self.state['engine']['api'] else 'Public API is off.'
        else:
            hint = 'Enter a port between 1 and 65535.'
        self.url_list.configure(values=urls)
        if self.url.get() not in urls:
            self.url.set(urls[0] if urls else '')
        state = 'normal' if urls else 'disabled'
        self.copy_address.configure(state=state)
        self.copy_speech.configure(state=state)
        self.copy_sdk.configure(state=state)
        self.address_hint.set(hint)

    def build_queue(self, tab):
        self.queue_status = tk.StringVar()
        self.queue_notice = tk.StringVar()
        toolbar = ttk.Frame(tab)
        toolbar.pack(fill='x', pady=(0, 8))
        ttk.Label(toolbar, textvariable=self.queue_status).pack(side='left')
        self.cancel_button = ttk.Button(toolbar, text='Cancel selected', command=self.cancel_selected, state='disabled')
        self.cancel_button.pack(side='right')
        ttk.Label(tab, textvariable=self.queue_notice).pack(side='bottom', anchor='w', pady=(6, 0))
        columns = ('number', 'voice', 'language', 'source', 'state', 'elapsed')
        scroll = ttk.Scrollbar(tab, orient='vertical')
        self.queue_tree = ttk.Treeview(tab, columns=columns, show='headings', yscrollcommand=scroll.set,
                                       selectmode='browse')
        self.queue_tree.bind('<<TreeviewSelect>>', self.update_cancel_button)
        self.queue_tree.bind('<Delete>', self.cancel_selected)
        for column, title, width in zip(columns, ('Request', 'Voice', 'Language', 'Source', 'Status', 'Time, s'),
                                        (65, 195, 90, 80, 120, 75)):
            self.queue_tree.heading(column, text=title)
            self.queue_tree.column(column, width=width)
        scroll.configure(command=self.queue_tree.yview)
        scroll.pack(side='right', fill='y')
        self.queue_tree.pack(side='left', fill='both', expand=True)

    def refresh_queue(self):
        jobs = self.state['jobs']
        active = sum(job[3] for job in jobs)
        waiting = len(jobs) - active
        self.queue_status.set(f'Active: {active} · Waiting: {waiting} · Limit: {self.state["queue_limit"]}')
        ids = {str(job[0]) for job in jobs}
        for item in self.queue_tree.get_children():
            if item not in ids:
                self.queue_tree.delete(item)
        position = 0
        for number, voice, language, running, seconds, source, *extra in jobs:
            if not running:
                position += 1
            record = self.state['voices'].get(voice)
            name = record['metadata']['Name'] if record else voice
            if extra and extra[0]:
                status = 'Cancelling'
            else:
                status = 'Running' if running else f'Waiting · {position}'
            values = (number, name, language, source, status, seconds)
            if self.queue_tree.exists(str(number)):
                self.queue_tree.item(str(number), values=values)
            else:
                self.queue_tree.insert('', 'end', iid=str(number), values=values)
        if self.queue_operation is not None and self.queue_operation.done():
            try:
                self.queue_operation.result()
                self.queue_notice.set('Cancellation requested.')
            except Exception as error:
                self.queue_notice.set(str(error))
            self.queue_operation = None
        self.update_cancel_button()

    def selected_request(self):
        selected = self.queue_tree.selection()
        if selected:
            return next((job for job in self.state['jobs'] if str(job[0]) == selected[0]), None)
        return None

    def update_cancel_button(self, _event=None):
        job = self.selected_request()
        allowed = job is not None and not (len(job) > 6 and job[6]) and self.queue_operation is None
        self.cancel_button.configure(state='normal' if allowed else 'disabled')

    def cancel_selected(self, _event=None):
        job = self.selected_request()
        if job is not None and (len(job) <= 6 or not job[6]) and self.queue_operation is None:
            self.queue_notice.set(f'Cancelling request #{job[0]}…')
            self.queue_operation = background_call(self.client.cancel_request, job[0])
            self.update_cancel_button()

    def base_url(self):
        return self.url.get()

    def apply_api(self):
        try:
            data = {'enabled': self.enabled.get(), 'host': self.host.get(), 'port': int(self.port.get())}
        except ValueError as error:
            messagebox.showerror('API settings', str(error), parent=self.root)
            return
        self.submit(self.client.settings, data, self.key.get(), notice='Applying public API settings…')

    def copy(self, value):
        self.root.clipboard_clear()
        self.root.clipboard_append(value)
        self.notice.set('Copied to clipboard.')

    def copy_example(self):
        model, voice, instruct = self.preview_voice()
        model = model or self.state['engine']['model']
        voice = voice or 'studio-<ID>'
        extras = {'language': self.language.get().split(' ', 1)[0]}
        if instruct:
            extras['instruct'] = instruct
        self.copy('import os\nfrom openai import OpenAI\n\n'
                  f'client = OpenAI(base_url={self.base_url()!r}, api_key=os.environ["QWEN3_TTS_API_KEY"])\n'
                  'with client.audio.speech.with_streaming_response.create(\n'
                  f'    model={model!r}, voice={voice!r},\n'
                  '    input="Today is a good day for a walk.",\n'
                  f'    response_format="pcm", speed=1, extra_body={extras!r},\n'
                  ') as response:\n    response.stream_to_file("speech.pcm")\n')

    def import_archive(self):
        value = filedialog.askopenfilename(filetypes=[('Forge', '*.q3fv')], parent=self.root)
        if value:
            self.submit(self.client.import_voice, Path(value), notice='Importing and preparing voice…')

    def import_folder(self):
        value = filedialog.askdirectory(parent=self.root)
        if value:
            self.submit(self.client.import_voice, Path(value), notice='Importing and preparing voice…')

    def refresh_voice_catalog(self):
        self.submit(self.client.refresh_voices, notice='Refreshing voice catalog…')

    def delete_voice(self):
        if self.operation is not None or not self.current_id:
            return
        voice = self.state['voices'].get(self.current_id)
        if voice and messagebox.askyesno('Delete voice', f'Delete "{voice["metadata"]["Name"]}" from this library?',
                                        parent=self.root):
            self.submit(self.client.delete_voice, self.current_id, notice='Deleting voice…')

    def refresh_outputs(self):
        try:
            outputs = sorted(output_devices(), key=lambda item: (item.name.casefold(), item.backend, item.occurrence))
        except Exception as error:
            outputs = []
            self.notice.set(f'Could not list audio outputs: {error}')
        self.output_choices = {'System default': None, **{output.label: output for output in outputs}}
        label = 'System default'
        if self.preview_output is not None:
            label = self.preview_output.label
            if self.preview_output not in outputs:
                label += ' (unavailable)'
                self.output_choices[label] = self.preview_output
        self.output_list.configure(values=list(self.output_choices))
        self.output_label.set(label)

    def select_output(self, _event=None):
        selected = self.output_choices[self.output_label.get()]
        try:
            save_output(self.preferences, selected)
        except OSError as error:
            self.refresh_outputs()
            self.notice.set(f'Could not save preview output: {error}')
        else:
            self.preview_output = selected

    def save_transcript(self):
        if self.current_id:
            self.submit(self.client.edit_transcript, self.current_id, self.transcript.get('1.0', 'end-1c'),
                        notice='Saving and preparing voice…')

    def reload_voice(self):
        if self.current_id:
            self.submit(self.client.reload_voice, self.current_id, notice='Reloading and preparing voice…')

    def replace_reference(self):
        if self.current_id:
            data = self.state['voices'][self.current_id]['metadata']
            extension = data['Extension']
            value = filedialog.askopenfilename(filetypes=[('Reference audio', '*' + extension)], parent=self.root)
            if value and Path(value).suffix.lower() != extension.lower():
                self.notice.set(f'Select a {extension} file.')
            elif value:
                self.submit(self.client.replace_reference, self.current_id, Path(value),
                            notice='Replacing audio and preparing voice…')

    def play(self):
        text = self.speech.get('1.0', 'end-1c')
        if not text.strip() or len(text) > 4000:
            self.notice.set('Enter up to 4000 characters of preview text.')
            return
        model, voice, instruct = self.preview_voice()
        if not model or not voice or (voice == 'voice-design' and (not instruct or len(instruct) > 4000)):
            self.notice.set('Select a voice or enter up to 4000 characters of voice description.')
            return
        language = self.language.get().split(' ', 1)[0]
        self.submit(self.play_pcm, model, voice, text, language, self.preview_output, instruct,
                    notice='Preview queued for playback…')

    def preview_voice(self):
        models = self.state.get('models', ())
        mode = self.preview_mode.get()
        if mode == 'CustomVoice':
            model = next((name for name in ('qwen3-tts-custom-voice', 'qwen3-tts-custom-voice-0.6b')
                          if name in models), None)
            return model, self.speaker.get(), None
        if mode == 'VoiceDesign':
            model = 'qwen3-tts-voice-design'
            return (model if model in models else None), 'voice-design', self.instructions.get().strip()
        record = self.state['voices'].get(self.current_id, {})
        model = record.get('model', self.state['engine']['model']) if record.get('ready') else None
        return model, self.current_id, None

    def play_pcm(self, model, voice, text, language, output, instruct=None):
        player = Playback(output)
        try:
            with self.client.preview(model, voice, text, language, instruct) as response:
                while not self.closing and (block := response.read1()):
                    player.push(block)
            if not self.closing:
                player.finish()
        except IncompleteRead:
            raise RuntimeError('Preview interrupted before playback finished.') from None
        finally:
            player.close()

    def submit(self, method, *args, notice):
        if self.operation is not None:
            return
        self.notice.set(notice)
        self.operation = background_call(method, *args)
        self.update_voice_actions()

    def update_voice_actions(self, _event=None):
        idle = self.operation is None
        editable = self.state['editable'] and idle
        current = self.state['voices'].get(self.current_id)
        self.import_button.configure(state='normal' if editable else 'disabled')
        self.refresh_button.configure(state='normal' if idle else 'disabled')
        clone = current and current.get('kind', 'Clone') == 'Clone'
        for index, button in enumerate(self.voice_buttons):
            button.configure(state='normal' if editable and current and (index >= 2 or clone) else 'disabled')
        self.transcript.configure(state='normal' if editable and clone else 'disabled')
        mode = self.preview_mode.get()
        presets = self.state.get('speakers', ())
        if tuple(self.speakers.cget('values')) != tuple(presets):
            self.speakers.configure(values=presets)
        if presets and self.speaker.get() not in presets:
            self.speaker.set(presets[0])
        for visible, widgets in ((mode == 'CustomVoice', (self.speakers, self.speaker_label)),
                                 (mode == 'VoiceDesign', (self.instruction_entry, self.instruction_label))):
            for widget in widgets:
                widget.grid() if visible else widget.grid_remove()
        model, _, _ = self.preview_voice()
        self.model_hint.set('Model files are unavailable on the core.' if mode != 'Library voice' and not model else '')
        self.preview_button.configure(state='normal' if idle and model else 'disabled')

    def select(self, event=None):
        selection = self.tree.selection()
        if selection and selection[0] != self.current_id:
            self.load_voice(selection[0])

    def load_voice(self, voice_id):
        self.current_id = voice_id
        data = self.state['voices'][voice_id]['metadata']
        self.transcript.configure(state='normal')
        self.transcript.delete('1.0', 'end')
        self.transcript.insert('1.0', data.get('Transcript') or '')
        synth = data.get('Synthesis')
        saved = 'Forge settings: ' + json.dumps(synth, ensure_ascii=False)[:220] if synth else ''
        description = (data.get('Description') or '')[:180]
        kind = self.state['voices'][voice_id].get('kind', 'Clone')
        self.metadata.set('\n'.join(filter(None, (f'{voice_id} · {kind}', description, saved))))
        self.update_voice_actions()

    def build_monitoring(self, tab):
        resources = ttk.LabelFrame(tab, text='Core resources', padding=10)
        resources.pack(fill='x')
        self.resource_labels = {}
        for row, title in enumerate(('Core process', 'System', 'NVIDIA GPU', 'PyTorch VRAM')):
            value = tk.StringVar(value='Waiting for resource data…')
            self.resource_labels[title] = value
            ttk.Label(resources, text=title).grid(row=row, column=0, sticky='nw', padx=(0, 20), pady=2)
            ttk.Label(resources, textvariable=value, wraplength=515, justify='left').grid(row=row, column=1, sticky='w', pady=2)

        models = ttk.LabelFrame(tab, text='Models', padding=10)
        models.pack(fill='x', pady=(12, 0))
        self.model_table = ttk.Treeview(models, columns=('model', 'status'), show='headings',
                                        selectmode='browse', height=5)
        self.model_table.heading('model', text='Model')
        self.model_table.heading('status', text='Status')
        self.model_table.column('model', width=360)
        self.model_table.column('status', width=160, stretch=False)
        self.model_table.pack(fill='x')
        self.model_table.bind('<<TreeviewSelect>>', self.update_download_controls)
        model_actions = ttk.Frame(models)
        model_actions.pack(fill='x', pady=(6, 0))
        self.download_button = ttk.Button(model_actions, text='Download', command=self.download_selected, state='disabled')
        self.download_button.pack(side='left')
        self.download_progress = ttk.Progressbar(model_actions, maximum=100, mode='determinate')
        self.download_progress.pack(side='left', padx=8, fill='x', expand=True)
        self.model_status_notice = tk.StringVar()
        ttk.Label(models, textvariable=self.model_status_notice, wraplength=560).pack(anchor='w', pady=(4, 0))
        self.last_model_statuses = None
        self.download_request = None
        self.download_error = ''

        logs = ttk.LabelFrame(tab, text='API logs', padding=10)
        logs.pack(fill='both', expand=True, pady=(12, 0))
        logs.columnconfigure(0, weight=1)
        logs.rowconfigure(2, weight=1)
        bar = ttk.Frame(logs)
        bar.grid(row=0, column=0, columnspan=2, sticky='ew')
        self.log_channel = tk.StringVar(value='Public API')
        channels = enable_clipboard(ttk.Combobox(bar, textvariable=self.log_channel,
                                                 values=('Public API', 'Management API'), state='readonly', width=19))
        channels.pack(side='left')
        channels.bind('<<ComboboxSelected>>', self.load_log)
        ttk.Button(bar, text='Refresh log', command=self.load_log).pack(side='left', padx=8)
        self.log_status = tk.StringVar()
        ttk.Label(logs, textvariable=self.log_status, wraplength=620).grid(row=1, column=0, sticky='w', pady=4)
        self.log_text = enable_clipboard(tk.Text(logs, wrap='word', height=10, state='disabled', font='TkFixedFont'))
        scrollbar = ttk.Scrollbar(logs, orient='vertical', command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scrollbar.set)
        self.log_text.grid(row=2, column=0, sticky='nsew')
        scrollbar.grid(row=2, column=1, sticky='ns')

    def load_log(self, _event=None):
        if self.closing:
            return
        channel = 'public' if self.log_channel.get() == 'Public API' else 'management'
        self.show_log('')
        self.log_status.set('Loading log…')
        request = background_call(self.client.log_tail, channel)
        self.log_request = request
        self.root.after(100, self.finish_log, request)

    def finish_log(self, request):
        if self.closing or self.log_request is not request:
            return
        if not request.done():
            self.root.after(100, self.finish_log, request)
            return
        self.log_request = None
        try:
            result = request.result()
            self.show_log(result)
            self.log_status.set('Latest log entries' if result else 'No log entries yet.')
        except Exception as error:
            self.log_status.set(str(error))

    def show_log(self, result):
        self.log_text.configure(state='normal')
        self.log_text.delete('1.0', 'end')
        self.log_text.insert('end', result)
        self.log_text.see('end')
        self.log_text.configure(state='disabled')

    def refresh_resources(self):
        resources = self.state.get('resources') or {}
        mib = 1024 ** 2
        if not resources:
            for value in self.resource_labels.values():
                value.set('Unavailable')
            return
        self.resource_labels['Core process'].set(
            f"PID {resources['pid']}  ·  CPU {format_percent(resources['cpu_percent'])}"
            f"  ·  RSS {format_mib(resources['rss_bytes'] / mib)}  ·  {resources['threads']} threads")
        self.resource_labels['System'].set(
            f"CPU {format_percent(resources['system_cpu_percent'])}  ·  RAM "
            f"{format_mib(resources['ram_used_bytes'] / mib)} / {format_mib(resources['ram_total_bytes'] / mib)}")
        gpus = '\n'.join(f"{gpu['name']}  ·  GPU {format_percent(gpu['utilization_percent'])}  ·  Device VRAM "
                         f"{format_mib(gpu['used_mib'])} / {format_mib(gpu['total_mib'])}" for gpu in resources['gpus'])
        self.resource_labels['NVIDIA GPU'].set(gpus or 'Unavailable')
        torch_vram = resources.get('torch_vram')
        self.resource_labels['PyTorch VRAM'].set(
            f"Allocated {format_mib(torch_vram['allocated_bytes'] / mib)}"
            f"  ·  Reserved {format_mib(torch_vram['reserved_bytes'] / mib)}" if torch_vram else 'Unavailable')

    def refresh_models(self, statuses, *, disconnected=False):
        if statuses != self.last_model_statuses:
            for item in self.model_table.get_children():
                if item not in statuses:
                    self.model_table.delete(item)
            labels = {'ready': 'Loaded', 'loading': 'Loading', 'warming': 'Warming up',
                      'available': 'Cached', 'missing': 'Files missing', 'error': 'Load failed'}
            for alias, record in statuses.items():
                state = labels.get(record['state'], record['state'])
                download = record.get('download') or {}
                if download.get('state') == 'downloading':
                    total = download['total_bytes']
                    state = f"Downloading {min(99, 100 * download['bytes'] // total)}%" if total else 'Preparing download…'
                elif download.get('state') == 'error' and record.get('downloadable'):
                    state = 'Download failed'
                values = record['model'], state
                if self.model_table.exists(alias):
                    self.model_table.item(alias, values=values)
                else:
                    self.model_table.insert('', 'end', iid=alias, values=values)
            self.last_model_statuses = statuses
        self.update_download_controls()
        if not statuses:
            self.model_status_notice.set('Core connection unavailable.' if disconnected
                                         else 'Model status unavailable from this core.')

    def update_download_controls(self, _event=None):
        statuses = self.last_model_statuses or {}
        selected = self.model_table.selection()
        record = statuses.get(selected[0], {}) if selected else {}
        download = record.get('download') or {}
        active = next((item['download'] for item in statuses.values()
                       if (item.get('download') or {}).get('state') == 'downloading'), None)
        allowed = record.get('downloadable') and not active and self.download_request is None
        self.download_button.configure(state='normal' if allowed else 'disabled')
        visible = active or download
        total, done = visible.get('total_bytes', 0), visible.get('bytes', 0)
        self.download_progress.configure(value=min(100, 100 * done / total) if total else 0)
        if self.download_error:
            notice = self.download_error
        elif self.download_request is not None:
            notice = 'Requesting download…'
        elif active:
            notice = f'{format_mib(done / 1024**2)} / {format_mib(total / 1024**2)}' if total else 'Checking Hugging Face…'
        elif download.get('state') == 'error':
            notice = download.get('detail', 'Download failed.')
        elif download.get('state') == 'complete':
            notice = 'Download complete.'
        else:
            notice = ''
        self.model_status_notice.set(notice)

    def download_selected(self):
        selected = self.model_table.selection()
        if not selected or self.download_button.instate(('disabled',)):
            return
        self.download_error = ''
        self.download_request = background_call(self.client.download_model, selected[0])
        self.update_download_controls()
        self.root.after(100, self.finish_download_request)

    def finish_download_request(self):
        if self.closing:
            return
        if not self.download_request.done():
            self.root.after(100, self.finish_download_request)
            return
        try:
            self.download_request.result()
        except Exception as error:
            self.download_error = str(error)
        self.download_request = None
        self.update_download_controls()

    def refresh(self):
        if self.closing:
            return
        if self.poll is not None and self.poll.done():
            try:
                before = self.state['settings'], self.state['engine']['api']
                self.state = self.poll.result()
                if before != (self.state['settings'], self.state['engine']['api']):
                    self.refresh_addresses()
            except Exception as error:
                self.api_state.set(f'Management connection unavailable: {error}')
                self.refresh_models({}, disconnected=True)
                self.poll = None
                self.schedule_refresh()
                return
            self.poll = None
        status = self.state['engine']
        if status['ready']:
            revision = (status['revision'] or 'local folder')[:20]
            self.model.set(f'{status["model"]} · Ready · {status["gpu"]} · {revision}')
        else:
            message = status.get('detail') or 'Loading and warming up the model…'
            path = status.get('checked_path', '')
            missing = ', '.join(status.get('missing', []))
            self.model.set('\n'.join(filter(None, (message, path, missing))))
        api_status = 'Public API is off'
        if status['api']:
            host, port = self.state['settings']['host'], self.state['settings']['port']
            mode = 'All interfaces' if host == '0.0.0.0' else 'This computer only'
            api_status = f'Public API is on · {mode} · port {port}'
        self.api_state.set(self.state['settings_error'] or api_status)
        self.refresh_queue()
        self.refresh_resources()
        self.refresh_models(self.state.get('model_statuses', {}))
        records = {voice_id: (record['metadata']['Name'], record['state'] or 'Waiting for model',
                              'Yes' if record['metadata'].get('ApiAvailable', True) else 'No')
                   for voice_id, record in self.state['voices'].items()}
        if records != self.last_records:
            for item in self.tree.get_children():
                if item not in records:
                    self.tree.delete(item)
            if self.current_id not in records:
                self.current_id = None
                self.transcript.configure(state='normal')
                self.transcript.delete('1.0', 'end')
                self.metadata.set('Select a voice from the library.')
            for voice_id, values in records.items():
                if self.tree.exists(voice_id):
                    self.tree.item(voice_id, values=values)
                else:
                    self.tree.insert('', 'end', iid=voice_id, values=values)
            self.last_records = records
        if self.operation is not None and self.operation.done():
            try:
                voice_id = self.operation.result()
                self.pending_selection = voice_id
                self.notice.set('Done.')
                self.poll = self.monitor.submit(self.client.state)
            except Exception as error:
                self.notice.set(str(error))
            self.operation = None
        if self.pending_selection and self.poll is None and self.tree.exists(self.pending_selection):
            voice_id = self.pending_selection
            self.pending_selection = None
            self.tree.selection_set(voice_id)
            self.tree.see(voice_id)
            self.load_voice(voice_id)
        self.update_voice_actions()
        self.schedule_refresh()

    def schedule_refresh(self):
        if not self.closing:
            if self.poll is None:
                self.poll = self.monitor.submit(self.client.state)
            self.root.after(350, self.refresh)

    def stop_polling(self):
        self.closing = True
        self.monitor.shutdown(wait=False, cancel_futures=True)
        for field, trace in self.address_traces:
            field.trace_remove('write', trace)

    def close(self):
        self.stop_polling()
        self.root.destroy()

    def disconnect(self):
        self.stop_polling()
        self.container.destroy()
        self.on_disconnect()

    def run(self):
        self.root.mainloop()
