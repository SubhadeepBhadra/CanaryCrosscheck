# CanaryCrosscheck 3.1 for Windows

**Upgrading from an earlier download?** Stop the old server with Ctrl+C. Extract this release into a fresh private folder. Copy just the existing `.env` beside the new `Run-Groq.bat` and double-click the batch file. Leave the old folder intact to preserve its history. Confirm that the terminal displays **CanaryCrosscheck 3.1**.

On the dashboard open **Agent trace**. Each step shows who chose it. Expand the step to see the first response category and any corrective request. The terminal prints the number of checks selected by Groq and the number of requests used to select them.

**One key is enough.** Use your Groq API key for a live run. The local planners, dashboard, database, tests and replay simulator do not need keys. You can use Python 3.14 on Windows. Python 3.12 and 3.13 are also supported by the launcher.

## 1. Open the project

Right-click the downloaded ZIP in File Explorer and choose **Extract All**. Choose a short, private folder outside OneDrive or any other shared location. In VS Code choose **File → Open Folder** and select the folder containing `Run-Groq.bat`, `start.py`, `requirements.txt` and `.env.example`.

The entire source is here. Disregard the earlier standalone Python launchers.

## 2. Create your private file

1. In VS Code's Explorer, right-click the top project folder and choose **New File**.
2. Name it exactly `.env`, including the leading dot. It belongs beside `Run-Groq.bat`. Leave `.env.example` unchanged.
3. Enter the line below. Place the cursor after the equals sign and paste your full, previously saved Groq key. Press **Ctrl+S**. Close that editor tab before taking any screenshots.

```dotenv
GROQ_API_KEY=
```

Keep the key on one line. Do not include the word Bearer. The [Groq key console](https://console.groq.com/keys) is where you manage keys. An existing masked key displayed in the console is incomplete.

The default model is `openai/gpt-oss-120b` on Groq. You only need a Groq credential. To use a different [Groq tool-calling model](https://console.groq.com/docs/tool-use/overview) available to your account, add a second line such as `GROQ_MODEL=openai/gpt-oss-20b`. This setting is optional.

Your file contains plaintext. Keep it private. Git and Docker ignore it in this distribution. Ordinary ZIP utilities can still include it.

## 3. Choose what to run

| Goal | Double-click in File Explorer | Result |
| --- | --- | --- |
| Test your Groq key and investigate a case | **Run-Groq.bat** | Checks model access, runs the agent, creates the upload ZIP and opens the local dashboard |
| Return the source without making a Groq call | **Make-Upload.bat** | Packages the project and the last short report if available. Uses no network and never reads your key |
| Explore without Groq | **run.bat** | Opens a local server. Visit [the dashboard](http://127.0.0.1:8000) |

The first launch of either server installs Python packages into an isolated `.venv` in this folder. This requires internet access. The live run uses your Groq quota. It makes one model access check and at most two selection requests per diagnostic step. Only an executed check spends diagnostic credits. Only Groq receives the API credential, as the authorization header. Planning uses aggregate synthetic checkout observations and tool descriptions. The application never edits your `.env`.

For a live run, keep the terminal open. The startup example investigates **I · Silent promotion declines** with seed 42 and six diagnostic credits. Groq chooses checks and the local tools run them. Review the finding in the dashboard. Nothing is deployed or approved automatically. Press **Ctrl+C** in the terminal to stop.

## 4. Send back the result

When you see **Ready to share**, upload **only** `CanaryCrosscheck-Upload.zip` from this folder. You can also send just `RUN-REPORT.json` for help interpreting a result. Nothing is sent automatically.

- `all_steps_groq` equal to `true` means every tool selection in the startup investigation came from Groq.
- `false` means the local planner took over. Check `provider_issue` for the final failure on that step.
- A rejected choice can recover. Look under `checks` → `attempts` for its exact category and the next outcome. `tool_call` is a native function call. `schema_choice` is a separate choice from a fixed list. Groq makes both decisions.
- `groq_selections` counts accepted choices. `planner_requests` includes retries and excludes model access checks. A retry can raise the request total without running an extra diagnostic.
- `review` set to `pending` means the simulation awaits your decision. It does not indicate an API failure.
- A status such as `key_rejected` or `rate_limit` means the initial provider check stopped the run.
- `not_run` indicates that no launcher report was available. It tells the recipient nothing about the validity of the key.

The report describes the last startup attempt, before human review. It excludes model replies, imported CSV rows, incident history and subsequent dashboard actions. The ZIP includes the original release files, the blank template and the report. Extra files, private settings, databases and virtual environments stay on your machine. The packager refuses to include changed release files. If it fails, do not share an older ZIP as a new result.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| Windows says no suitable Python runtime | In a VS Code terminal, run `py --list` and `python --version`. If Python 3.14 is on PATH, try `python -I start.py groq` in the extracted folder. |
| Windows shows the batch file in an editor | Double-click it in File Explorer, or run `.\Run-Groq.bat` in a VS Code PowerShell terminal in the project folder. |
| Missing file or invalid key | Check that the name is exactly `.env`, the file is saved and the key is complete. A masked key or a file named `.env.txt` will fail. |
| Key rejected or model unavailable | Check [your Groq project](https://console.groq.com/keys). For a model error, check the [model list](https://console.groq.com/docs/models) and set the optional model if needed. |
| A retry succeeded | The earlier request was rejected and no tool ran for it. No manual action is needed. |
| `unavailable_tool`, `unexpected_arguments` or `multiple_tool_calls` | A response requested a disallowed check, included inputs or selected several checks. Inspect the next attempt for recovery. |
| `rate_limit` or `access_denied` | Check your quota or permissions before starting another session. |
| No new ZIP created | Extract a fresh copy and create only the private `.env`. Keep the example and source files unchanged. |
| No browser opens | Open the local dashboard address printed in the terminal. The live port changes at each launch. |

See [README.md](README.md) for architecture, tests, the data simulator and the optional Kubernetes lab.
