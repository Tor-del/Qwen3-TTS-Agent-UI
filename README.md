# Qwen3 TTS Agent Desktop

The English-language Tkinter client manages a running Qwen3 TTS Agent core over HTTP or HTTPS. Install CPython 3.13 x64 with Tk and `uv`, then run these commands from this directory.

The [latest Windows x64 release](../../releases/latest) also provides a standalone ZIP. Extract the application folder and run `Qwen3-TTS-Agent-UI.exe`.

```powershell
.\install.ps1
.\start.cmd
```

In the connection window, enter the URL of the core's management listener and its Bearer key. For a core started locally on Windows with its default launcher, use `http://127.0.0.1:8881` and **Load key file…** to select the file printed by the core. You can also supply the key in `QWEN3_TTS_ADMIN_KEY` or `QWEN3_TTS_ADMIN_KEY_FILE`. For HTTPS with a private CA, select its PEM certificate under **Trusted CA certificate** and use the hostname on the server certificate.

Paste the key directly into the key field or use **Load key file…**. Text fields support Ctrl+A, Ctrl+C, Ctrl+V, Ctrl+X and a right-click editing menu.

The client saves the management URL, optional CA path, and preview output device in `data/preferences.json` beside the application. On Windows, a successful connection saves the management key encrypted with DPAPI for the current Windows user. The client fills the key for the saved management URL. **Disconnect** returns to the connection window. The core continues running when the window closes.

Use **Voices** for voice management and preview, **Queue** for active and waiting requests, **API** for public listener settings, and **Monitoring** for core resource usage and the two API logs. **Preview output** selects the local audio device and defaults to the system device.

To fetch missing model files, select the model under **Monitoring → Models** and click **Download**. The download runs on the core and continues if you close the desktop. The progress bar and model status update while you are connected.

In **Voices → Preview**, set **Voice source** to **Library voice**, **CustomVoice** to select a speaker preset, or **VoiceDesign** to enter a voice description. Preview uses the core's shared synthesis queue. The core must have local model files for the selected source. Use **Import…** for saved clone, CustomVoice and VoiceDesign voices from a Forge archive or voice folder.

Run `.\.venv\Scripts\python.exe -m unittest -v` for client tests. To measure public API streaming and local device delivery while listening, run `.\.venv\Scripts\python.exe measure.py http://127.0.0.1:8880 VOICE_ID --runs 1 --play`. The benchmark reads `QWEN3_TTS_API_KEY` or prompts for the public key.
