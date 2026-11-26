# Jarvis Local AI

Jarvis is a Python voice-to-voice desktop assistant for Windows. It transcribes speech with Whisper, uses Llama 3 to understand requests in context, and reads replies aloud with Piper. The language model can select Python actions for everyday desktop tasks.

## Try it without models

Run the demo from the repository root with Python 3.11 or later. It uses the Python standard library.

```powershell
git clone https://github.com/Pushkar3119/Jarvis.git
cd Jarvis
python -m jarvis --demo
```

| Try saying or typing | What Jarvis does |
| --- | --- |
| `Explain what is on the screen` | Explains text captured from the primary display using local OCR. |
| `Summarize my clipboard` | Explains the current Windows clipboard text. |
| `How much CPU and RAM am I using?` | Reports CPU load and memory usage. |
| `Preview sorting the inbox` | Shows how files would be grouped by type. |
| `Organize the inbox` | Moves the previewed files after confirmation and skips existing destinations. |
| `Start the demo server` | Starts a named development project after confirmation. |

The text demo uses sample desktop text and system metrics. It sorts real files in a temporary inbox and serves a small test page over loopback. Use `Stop the demo server` to stop it or `quit` to end the session and clean up.

```text
You: Preview sorting the inbox
Jarvis: Would organize 3 files in inbox into Documents (2), Spreadsheets (1).
You: Organize the inbox
Jarvis: Would organize 3 files in inbox into Documents (2), Spreadsheets (1). Move these files? Please answer yes or no.
You: yes
Jarvis: Organized 3 files in inbox. Skipped 0.
```

## Run with local models on Windows

Use 64-bit Python 3.11 or 3.12. Run the setup commands in PowerShell from the repository root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item config.example.toml config.toml
```

Install Ollama for Windows, start it, and download Llama 3 once. For local-only operation after setup, set `disable_ollama_cloud` to `true` in `~/.ollama/server.json` and restart Ollama. [Ollama Windows setup](https://docs.ollama.com/windows), [Local-only settings](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features)

```powershell
ollama pull llama3
```

Start model-powered text chat and desktop automation with the following command.

```powershell
.\.venv\Scripts\python.exe -m jarvis
```

For hands-free mode, download the Whisper model and the Piper voice referenced by `config.toml`. Start the app with `--voice`, allow it to calibrate the default microphone, then speak a request. Say `yes` to confirm a proposed file move or server launch. Say `quit` to exit.

```powershell
.\.venv\Scripts\python.exe -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='Systran/faster-whisper-base.en', local_dir='models/whisper-base.en')"
.\.venv\Scripts\python.exe -m piper.download_voices --data-dir models/piper en_US-lessac-medium
.\.venv\Scripts\python.exe -m jarvis --voice
```

Screen explanation uses Tesseract with English language data. Install Tesseract and put `tesseract.exe` on `PATH` to enable this action. [Tesseract installation](https://tesseract-ocr.github.io/tessdoc/Installation.html)

## Configure folders and development projects

In `config.toml`, set each `[folders]` alias to the directory you want Jarvis to organize. Set each `[projects.<alias>]` to a working directory and a list of command arguments. The example defines an `inbox` folder and a `site` project. Point those entries at existing directories or create `inbox` and `site` beside the config file to try them. Refer to those aliases in requests such as `Start the site server`. Relative paths are resolved from the config file's directory.

Jarvis passes the model a list of aliases and validates the returned action before running it. Server commands come from the configuration file. Folder sorting applies only to top-level files, and development servers started by Jarvis are stopped when the session ends. Server output is logged in the session's temporary directory.

## How a voice turn works

```text
Microphone -> Whisper transcription -> Llama 3 via Ollama
                                           |
                                    Validated action
                                           |
Speakers <- Piper speech synthesis <- Jarvis reply
```

Jarvis keeps recent conversation in memory. For screen and clipboard questions, the text is sent to the local model in a separate explanation request. Model weights and local configuration live outside the tracked project files.
