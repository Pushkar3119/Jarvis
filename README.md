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

The workbench opens in your default browser. The demo uses sample desktop data and simulates device controls and app launches. It makes real file moves in a temporary workspace. Use `Ctrl+C` in the terminal to close the session and stop its servers. For the terminal demo, run `python -m jarvis --demo`.

## Control Windows with your voice

| Say | What Jarvis does in local mode |
| --- | --- |
| “Open Chrome” or “Open Notepad” | Opens a Windows app by its Start menu name. |
| “Switch to Chrome” or “Minimize Chrome” | Brings an open window to the front or minimizes it. |
| “Close Notepad” | Asks for approval, then requests a normal window close. Windows can show a save prompt. |
| “Set volume to forty percent” or “Turn volume down by ten” | Changes the default audio output. “Mute” and “Unmute” work independently. |
| “Lower brightness by fifteen percent” or “Set brightness to sixty percent” | Adjusts the first display Windows can control. Display support depends on the monitor and its driver. |
| “Open Downloads” or “Open resume.pdf” | Opens a known folder or finds a document by name in Desktop, Documents, Downloads, and configured folders. |
| “Open Bluetooth settings” or “Open display settings” | Opens the requested Windows Settings page. |
| “Open YouTube channel at MKBHD” or “Play Me at the zoo on YouTube” | Opens a direct channel or video link when it can resolve the name. It opens search results when there is no match. |
| “Search YouTube for Python asyncio” or “Search the web for tomorrow’s weather” | Opens the search results in your default browser. Follow a YouTube search with “Play the first YouTube result” to select a video by rank. |
| “Open the link I copied” | Opens an HTTP or HTTPS link from the clipboard. |
| “Pause playback,” “Resume playback,” or “Next track” | Sends a playback command to the active Windows media player. |
| “Check my battery” or “Take a screenshot” | Reads power status or saves a PNG under `Pictures/Jarvis`. |

Say “What can you do?” for a spoken list. Voice recognition and desktop command handling run locally. Web searches and YouTube use your internet connection.

## Navigate apps, type, and manage files

| Say | What happens |
| --- | --- |
| “Show numbers,” then “Click seven” | Labels visible accessible controls in the foreground Windows app. Say “Show grid” for sixteen numbered screen positions, or “Drag four to eight” to drag between them. |
| “Scroll down two pages” or “Press Control plus S” | Sends scrolling or a keyboard shortcut to the foreground app. |
| “Type Project Update” or “Start dictation” | Enters text into the focused field. While dictating, say “New paragraph,” “Comma,” or “Stop dictation.” |
| “Select the last sentence” or “Replace the heading with Project Update” | Selects the sentence before the caret or replaces the first line in a focused text editor. “Replace selected text with…” edits the current selection. |
| “Switch tabs,” “Go to the ChatGPT tab,” or “Switch to the second tab” | Selects an open browser tab and confirms the selected title. Say “Show tabs” to hear the available titles or “Find deadline on this page” to search the current page. |
| “Fill in my saved contact details and read them back” | Previews which accessible fields will be filled, writes the values you approve, and reads them back. “Type my email address” enters one saved value into the focused field. |
| “Find the PDF I downloaded yesterday” | Searches known Windows folders and `[folders]` locations. Say “Open file result two,” “Rename it to Internship Form,” or “Move it to Documents.” |
| “Undo the last file move” | Restores the last move, rename, or inbox sort from this session. Files with changed contents or occupied destinations are skipped. |
| “Put Chrome on the left and VS Code on the right” | Arranges two open windows side by side. “Put Chrome on the left” moves one window. |
| “List audio outputs,” then “Switch audio to headphones” | Lists connected playback devices and changes the default Windows output. |
| “Hey Jarvis, show numbers” or “Cancel” | Starts a request with the configured wake phrase. Cancel dismisses the screen selection, exits dictation, or declines a pending approval. |

Use `wake_word = "Hey Jarvis"` in `[voice]` to require a wake phrase. Say the command in the same utterance or immediately after the phrase. Approval replies, dictation, and the next command after a numbered overlay or file search can follow without the wake phrase. Set the value to `""` for continuous command listening.

Add the contact values you want to use in `[contact]` in your local `config.toml`. Jarvis fills recognized editable fields in the foreground app after approval. Use a separate spoken click to submit a form. Screen-label coverage depends on the controls the app exposes to Windows. The numbered grid is available for screen positions across apps.

## Run a task by voice

### Give Jarvis a goal

Say **“Hey Jarvis, take over and ...”** followed by the result you want. You can also say **“Start an agent task”**, describe the goal in several sentences, and say **“Run the task.”** Start with the relevant app or browser page on screen when the goal refers to the current window.

Try **“Hey Jarvis, take over and open Notepad and write a three-item packing checklist.”** When you name an installed Windows app at the start of a goal, Jarvis opens it and verifies it is in front. For a short Notepad draft, the local model writes the content, and Jarvis reads it back from a new document before confirming it is ready.

Jarvis uses Windows accessibility to identify controls. When those controls are missing, it can read a screenshot with local Windows OCR or pass the image to a configured local vision model. The model chooses one action at a time. Jarvis performs the clicks, drags, scrolling, text entry, and shortcuts, then re-reads the screen to decide what to do next. It checks for visible evidence before declaring a result.

Press **Escape** or say **“Cancel task”** to stop. Jarvis asks for approval before detected send, upload, purchase, or delete actions. The screen and short task memory stay in the local session.

For the vision-enabled configuration in `config.example.toml`, install the Windows dependencies and pull the Qwen model into your local Ollama server.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
ollama pull qwen3-vl:2b-instruct
```

### Use a known sequence

You can combine desktop actions in one request. Try **“Hey Jarvis, open Notepad, then type This is my voice test.”** For a longer request, say **“Hey Jarvis, start a task.”** Describe the steps in separate sentences, then say **“Run the task.”** Jarvis stops at a step it cannot complete and reports which one stopped.

- **Drive to Gemini.** Say “Open Google Drive, then open University Question Paper, then open 2019 Pattern, then open Blockchain Technology. Download the question papers, attach them to Gemini, and type the prompt Give me the most frequently asked questions.” Jarvis saves the papers under `Downloads/Jarvis`, reads back the attachment names for approval, and leaves the prompt as a draft. The attachment limit depends on Gemini. [Gemini attachment limits](https://support.google.com/gemini/answer/14903178?hl=en)
- **WhatsApp draft.** Say “Open WhatsApp, go to the chat with Alex, and type the message I'll be there at noon.” Jarvis opens the matching chat and types a draft for you to review.
- **Other desktop tasks.** Combine app and tab switches, named button clicks, text entry, keyboard shortcuts, and file commands. When Ollama supplies steps for an unfamiliar request, Jarvis reads back the plan before executing it.

These account workflows use a separate Chrome or Edge profile. To connect an account, say **“Hey Jarvis, sign in to the task browser for Google Drive”** or **“Hey Jarvis, sign in to the task browser for WhatsApp.”** Sign in or link WhatsApp in the browser window, then close that window. The profile keeps the sign-in for your next task. [Chrome profile behavior](https://developer.chrome.com/blog/remote-debugging-port)

## Desktop context and project tools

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
    A[Voice via Whisper or typed request] --> B{Recognized desktop command?}
    B -->|Yes| C[Resolve the typed action and target]
    B -->|Conversational request| M[Llama 3 selects an action]
    M --> C
    C --> D{Approval required?}
    D -->|Yes| E[Present plan and await approval]
    D -->|No| F[Run the Python action]
    E -->|Approved| F
    E -->|Declined| G[Return result]
    F --> G
    G --> H[Workbench, terminal or Piper speech]
```

- **Structured routing.** Clear desktop commands resolve directly to typed actions with the app name, percentage, or search text taken from the request. For conversational tools, Jarvis narrows the allowed actions and validates the model's response. It resolves folder and project aliases from the request or a clear follow-up.
- **Inspect and approve.** A file sort snapshots its plan. A single-use approval applies only that plan. The workbench shows the chosen action, target, status, and timings.
- **Local context.** Recent exchanges stay in memory. Screen and clipboard text go to a separate Llama 3 explanation request. The workbench has a loopback address and a per-session access key.

## Validate the project

The automated tests cover approval, destination collisions and undo, wake-word handling, desktop command parsing, and local browser access. GitHub Actions runs them on Windows and Ubuntu.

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

Add `[shortcuts]` entries for files, folders, or trusted applications you want to open by name. For example, `resume = "~/Documents/Resume.pdf"` enables “Open resume”. If you already set up Jarvis, rerun the `pip install -r requirements.txt` command to install the Windows control dependencies.

Local mode reads text from the Windows clipboard. For screen explanations, install Tesseract with English language data and add `tesseract.exe` to `PATH`. [Tesseract setup](https://tesseract-ocr.github.io/tessdoc/Installation.html)

### Hands-free voice mode

Download the Whisper model and Piper voice referenced by `config.toml`, then start the voice session. The example uses Whisper Small English for local speech recognition. [Whisper model files](https://huggingface.co/Systran/faster-whisper-small.en)

```powershell
.\.venv\Scripts\python.exe -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='Systran/faster-whisper-small.en', local_dir='models/whisper-small.en')"
.\.venv\Scripts\python.exe -m piper.download_voices --data-dir models/piper en_US-lessac-medium
.\.venv\Scripts\python.exe -m jarvis --voice
```

Say **“Hey Jarvis”** and wait for **“I'm listening”**, then speak your command. You can also say **“Hey Jarvis, open Chrome”** in one utterance. Say `yes` or `no` for approvals. Set a custom phrase with `wake_word` in `[voice]`, or set it to `""` for direct commands.

### Start listening after Windows sign-in

Run this once to add Jarvis Voice to your Windows Startup folder. Jarvis listens in the background after you sign in. The microphone audio is processed on your laptop.

```powershell
.\.venv\Scripts\python.exe -m jarvis --install-startup
```

Use `python -m jarvis --voice-status` in the same environment to see the listener state, selected input, wake detection, and the action and outcome of the latest command. If Windows loses the microphone after sleep or disconnection, Jarvis retries. Set `microphone` in `[voice]` to part of another Windows input device's name to choose it explicitly.

Say **“Hey Jarvis, stop listening”** or run `python -m jarvis --stop-voice` to stop the current session. Run `python -m jarvis --remove-startup` to remove the sign-in shortcut.
