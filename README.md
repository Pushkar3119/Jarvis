# Jarvis Local AI

Jarvis turns natural-language requests into desktop actions you can inspect. It uses Whisper for speech recognition, Llama 3 through Ollama to select an action, and Piper to speak the result. Python handles the desktop work and asks for approval before moving files or starting a development server.

[![Verify Jarvis](https://github.com/Pushkar3119/Jarvis/actions/workflows/verify.yml/badge.svg)](https://github.com/Pushkar3119/Jarvis/actions/workflows/verify.yml)

![Jarvis workbench showing a clipboard summary and three proposed file moves awaiting approval](docs/workbench.png)

## Try the demo

The browser demo runs with the Python 3.11+ standard library. Use **Organize files** to inspect the proposed moves. Choose **Approve**, then run **Preview folder sort** again to see the result. Try **Start dev server** to launch a real loopback server and open its test page.

```sh
git clone https://github.com/Pushkar3119/Jarvis.git
cd Jarvis
python -m jarvis --demo --app
```

The workbench opens in your default browser. The demo uses sample screen, clipboard, and system data. It makes real file moves in a temporary workspace. Use `Ctrl+C` in the terminal to close the session and stop its servers. For the terminal demo, run `python -m jarvis --demo`.

| Ask Jarvis | What happens in local mode |
| --- | --- |
| “Explain what’s on my screen.” | Captures the primary display, extracts text with local OCR, and explains the text. |
| “Summarize my clipboard.” | Reads text from the Windows clipboard and sends it to local Llama 3 for a summary. |
| “How much CPU and RAM am I using?” | Reads live CPU and memory figures using psutil. |
| “Preview sorting the inbox.” | Groups top-level files by extension and reports the planned destinations. |
| “Organize the inbox.” | Applies the approved plan and skips files that changed or would overwrite an existing destination. |
| “Start the site server.” | Launches the command for the named project after approval and tracks it for cleanup. |

## How decisions become actions

```mermaid
flowchart LR
    A[Voice via Whisper or typed request] --> B[Llama 3 selects an action]
    B --> C[Resolve a configured target from the conversation]
    C --> D{Approval required?}
    D -->|Yes| E[Present plan and await approval]
    D -->|No| F[Run the Python action]
    E -->|Approved| F
    E -->|Declined| G[Return result]
    F --> G
    G --> H[Workbench, terminal or Piper speech]
```

- **Structured routing.** Jarvis narrows the allowed actions to the current request and validates the model's response. It resolves folder and project aliases from the user's request or a clear follow-up, and asks for clarification when needed.
- **Inspect and approve.** A file sort snapshots its plan. A single-use approval applies only that plan. The workbench shows the chosen action, target, status, and timings.
- **Local context.** Recent exchanges stay in memory. Screen and clipboard text go to a separate Llama 3 explanation request. The workbench has a loopback address and a per-session access key.

## Validate the project

The automated tests cover the shared approval flow, destination collisions, invalid targets, local browser access, and repeated approvals. GitHub Actions runs them on Windows and Ubuntu.

```sh
python -m unittest discover -s tests -v
```

The [routing evaluation](evals/routing.json) scores 24 labeled prompts for an exact action and target match. It includes paraphrases, ambiguous aliases, quoted requests, and follow-ups. The command runs the router against the installed model and reports per-case results and median routing time.

```sh
python -m jarvis.evaluate --model llama3
python -m jarvis.evaluate --model llama3 --json
```

In a Windows run with Ollama 0.40.18, `llama3.2:1b-instruct-q4_K_M` matched 24 of 24 routing cases. The live workflow also checked CPU and RAM, moved files after approval, and started and stopped a loopback server. A generated recording exercised the Whisper-to-Piper voice path.

## Run on Windows with local models

Use 64-bit Python 3.11 or 3.12. In PowerShell, set up the Python dependencies and copy the sample configuration. The sample uses an `inbox` folder for sorting and a `site` folder for the dev server.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item config.example.toml config.toml
New-Item -ItemType Directory -Path inbox, site -Force | Out-Null
```

Install and start Ollama for Windows, then pull the model named in `config.toml`. The example uses `llama3`. For local-only operation after setup, set `disable_ollama_cloud` to `true` in `~/.ollama/server.json` and restart Ollama. [Ollama Windows setup](https://docs.ollama.com/windows) · [Local-only settings](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features)

```powershell
ollama pull llama3
.\.venv\Scripts\python.exe -m jarvis --app
```

For a smaller download, run `ollama pull llama3.2:1b-instruct-q4_K_M` and set `model = "llama3.2:1b-instruct-q4_K_M"` in `config.toml` before launching Jarvis. [Llama 3.2 model details](https://ollama.com/library/llama3.2:1b-instruct-q4_K_M)

Start by asking **Check CPU and RAM** for live readings. Add a sample file to `inbox`, then try **Organize files** and review the plan before approving. For your own folders and development projects, edit the corresponding `[folders]` and `[projects.<alias>]` entries in `config.toml`.

Local mode reads text from the Windows clipboard. For screen explanations, install Tesseract with English language data and add `tesseract.exe` to `PATH`. [Tesseract setup](https://tesseract-ocr.github.io/tessdoc/Installation.html)

### Hands-free voice mode

Download the Whisper model and Piper voice referenced by `config.toml`, then start the voice session. After microphone calibration, speak a request. Say `yes` or `no` when Jarvis prompts for approval and `quit` to exit.

```powershell
.\.venv\Scripts\python.exe -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='Systran/faster-whisper-base.en', local_dir='models/whisper-base.en')"
.\.venv\Scripts\python.exe -m piper.download_voices --data-dir models/piper en_US-lessac-medium
.\.venv\Scripts\python.exe -m jarvis --voice
```
