# The Office

**Run your Claude Code sessions as a team instead of a pile of terminals.**

One board shows every session you have open and which one needs you. Every session knows who its teammates are and what they are working on, so they reuse each other's work, ask each other for things, and start new agents when a job belongs to someone else. You stop being the messenger.

![The Office: a family tree of the team; three sessions wait for a decision and are numbered by urgency; the question of number 3 is open at the bottom with a Répondre button](docs/screenshot.jpg)

*Fictional team. The board is in French.*

About 4,200 lines of Python and one HTML file. No dependencies, no API key, nothing leaves your machine.

## The problem

Claude Code is good enough that you stop running one session and start running five. One on the backend, one on the site, one writing copy, one fixing a client's store. Then two things go wrong.

**You lose track.** Five terminal tabs with names that say nothing. One is blocked on a permission prompt and has been for ten minutes. One finished long ago and is waiting for you. One is still working. You find out by clicking through all of them.

**Each session works alone.** The copywriting session needs a demo page, so it either builds one badly from the wrong folder or asks you. You open the site session and explain the request. Later you go back and explain the result. Meanwhile a third session runs the same searches the first one ran this morning, because nobody told it the work was done. Every session is capable, and none of them knows the others exist.

The Office fixes both.

## What it does

### 1. A board that tells you where to look

The board (in French) is a family tree: the owners, the manager, the departments, and under each department the sessions open right now. The title is the one the session already has, so it says what the session is about, not which folder it sits in. Sessions that need you are numbered: permissions first, then the longest wait.

| State | Meaning |
|---|---|
| permission | stopped on a permission prompt |
| decision | asked you something: an `AskUserQuestion` nobody answered, or a question in its last text |
| travaille | in the middle of a turn |
| au repos | nothing to do for you |

A question found in the text of an answer (a question mark, or one of a few French phrases such as "il me manque ton", listed once in `tree.py`) is marked "détecté automatiquement": it can be wrong, and it can miss a request. So an idle agent that declared nothing is shown as "Cet agent n'a pas dit s'il attend quelque chose", with the end of its last message. An agent that ends its answer with one of these lines says itself how it stands, and nothing is guessed (bold, code, a list mark, case, the accent and the spaces around the colons do not matter; FINI or PAUSE with a question in it counts as a decision):

```text
ÉTAT : QUESTION : <one sentence>
ÉTAT : FINI : <one sentence>
ÉTAT : PAUSE : attend <who or what>
```

Click a session to read its question word for word. **Répondre** opens that session on claude.ai in a new tab, when Claude Code gave it a link there (a session under Remote Control), so you answer it from the same page, on your computer or your phone. On a phone every department starts folded, with its numbers on the right:

<img src="docs/screenshot-phone.jpg" width="300" alt="The same board on a phone: departments folded, numbered decisions on the right">

To get the `ÉTAT` line from every agent, ask for it in your `team.md` (see [Teach it your team](#teach-it-your-team)). Departments come from `departments.json` (see [examples/departments.json](examples/departments.json)); a session that fits none is under "Sans équipe".

### 2. Any conversation, one click away

Click a session, then **Lire la conversation**, and that agent's conversation opens next to the board: what you asked, what it answered, which tools it used. It refreshes while you read. You no longer switch terminals to find out where something stands.

### 3. Agents that know their team

When a session starts, it is told who else is working, without you typing a word:

```text
[The Office] Your teammates right now (other Claude Code agents working for the same person):
- [api] Refactor the auth module | working now | last asked: "Move the login flow to short-lived tokens with refresh, keep the tests green"
- [webapp] Build the checkout flow | idle at its prompt | last asked: "Wire the cart to the new payment endpoint"
- [docs] Write the v2 release notes | mid-turn, waiting on the user for a permission
```

It hears about the team again only when the team changes: someone arrives, leaves, or moves to a new subject.

It also receives a short set of rules. Before researching or building something, check whether a teammate already did it, and read that conversation instead of redoing the work. If a job belongs to another area, ask the agent there. If nobody covers that area, start an agent there. When you finish something a teammate is waiting for, tell it.

Your own rules (`team.md`, see [Teach it your team](#teach-it-your-team)) arrive the same way, and they stay live: edit the file and every running session receives the new version with its next prompt, once. No restart, no telling each agent.

### 4. Agents that talk to each other, and hire

Each agent gets one small command-line tool:

```text
agent.py who                      who is working on what
agent.py read <agent>             read another agent's conversation
agent.py tell <agent> <message>   leave it a message
agent.py tell all <message>       leave the same message for every agent on the board
agent.py inbox --wait 300         wait for the answer
agent.py new <directory> <task>   start a new agent, in its own terminal
```

`<agent>` is loose: a folder name, a few words of a title, or the start of a session id.

Here is an exchange from a test run (task text shortened, folder renamed). One agent started another and gave it a task. The new one opened in its own terminal, already knew its teammates from the briefing, and reported back by itself:

```text
$ agent.py new C:\work\project "Team check: list who is in the office, then tell the agent that created you how many you saw and whether your briefing listed them."
New agent started in C:\work\project.

$ agent.py inbox --wait 240
- from project: READY - I saw 8 agents (including me). My session-start briefing already listed my teammates: yes.
```

### 5. A button to add an agent

**Nouvel agent** on the board asks for a folder and a task, then opens a terminal running Claude Code there, already working on it.

### 6. A task list, and a runner that works through it

Not everything needs a conversation. Put work on the list (**Nouvelle tâche** on the board, or `agent.py task add` from any agent) and press **Lancer les tâches**. The runner takes each ready task in turn, hands it to a worker, and shows that worker as a desk while it runs. A task can wait for others (`--after T-1,T-2`), gets a limited number of attempts, and ends as done, or as blocked with the reason, so the ones that need you are the ones you see.

```text
$ agent.py task add ./webapp "Pricing page copy" "Three tiers, plain language, no claims we cannot back." --kind cheap
Queued as T-4.
$ agent.py task add ./webapp "Review the pricing page" --after T-4
Queued as T-5.
```

**Several at once, without collisions.** Set `"parallel": 3` in `config.json` and the runner keeps three workers busy. The list never hands out a task while another one is running in the same folder, or in a folder above or below it. Tasks in `webapp/pricing` and `webapp/blog` run together; two tasks in `webapp` take turns. No worktrees, no merge step: the folder is the lock.

**Checks: proof instead of a worker's word.** A headless worker may have no shell, so it cannot know that the tests pass. Define the commands that prove things in `config.json`, and let a task name one:

```json
{ "parallel": 3,
  "checks": { "tests": "python -m unittest discover -s tests",
              "build": "npm run build" } }
```

```text
$ agent.py task add ./api "Add the refund endpoint" "..." --check tests
```

When the worker says done, the runner runs the check in the task's folder. Exit code 0 and the task is done. Anything else and the task goes back to a worker with the command's output, until it is out of attempts; then it is blocked, with the output on the board. A task can only pick a check by name. The commands live in your config, so an agent that queues work cannot make the runner execute something you did not write.

By default the worker is a headless Claude Code session (`claude -p`) in the task's folder. If you already have your own engine, with planning, an independent review, model routing, plug it in with two lines of config (see [Your own worker](#your-own-worker)). The author runs it this way: a real run went plan, write, review, fix, second review, and came back blocked because the reviewer would not accept the result, with every finding listed on the board.

### 7. A floor manager

**Gestionnaire** on the board opens a Claude Code session with one job: run the team. You give it a goal. It keeps the task list, hands file work to the runner and anything that needs a shell or a browser to a live agent, sleeps until something changes (`agent.py wait`), checks what comes back, retries what was unclear, and comes to you only for what is yours to decide: money, anything sent to a client or published, anything that cannot be undone, and whatever is blocked twice.

Its rulebook is [`manager.md`](manager.md), a plain file you can edit. The manager receives it as the output of its first command, `agent.py manager start`, not by opening the file: a session has to ask you before it reads outside its own project. The other agents are told who the manager is, and close the tasks it assigns them with `task done` or `task blocked`.

From a test run, the manager's own report after a small goal:

```text
The test run worked. One cheap task went through the task runner, passed review, and wrote the file.
- Result: task T-2 is done. hello.md holds exactly one line. I checked the bytes myself: 27 bytes, no extra lines.
- Nothing else touched: the only other file in that folder is dated this morning, so the earlier test left it, not this one.
- Still running / needs you: nothing.
```

And when the goal needs a shell, it hires. Asked how many tests a folder had and whether they passed, the manager started a live agent, slept, was woken by that agent's message 20 seconds later, and reported, 57 seconds after it was started:

```text
system/orchestration has 79 unit tests, and all of them pass.
- Who ran it: a new live agent, "System orchestration unit tests". The tests took 1.05 seconds and the result was OK.
- How I checked: I read its conversation as well as the message it sent me. I didn't run the tests myself.
- Still open: nothing. That agent is idle at its prompt, so you can close its window.
```

The task list is the memory, not the manager. When its session gets long it writes the state into the list and steps down, and a fresh manager carries on from there.

## Quick start

1. Clone this repo.

2. Start the server:

   ```bash
   python office.py --allow-spawn     # http://127.0.0.1:8741
   ```

   Leave out `--allow-spawn` if you do not want the board or the agents to start new sessions.

3. Add the hook to your Claude Code settings. Use `~/.claude/settings.json` to cover every project, or a project's `.claude/settings.json` for that project only. Every event runs the same file:

   ```json
   {
     "hooks": {
       "SessionStart":     [{ "hooks": [{ "type": "command", "command": "python /ABSOLUTE/PATH/the-office/hook.py" }] }],
       "UserPromptSubmit": [{ "hooks": [{ "type": "command", "command": "python /ABSOLUTE/PATH/the-office/hook.py" }] }],
       "PostToolUse":      [{ "matcher": "*", "hooks": [{ "type": "command", "command": "python /ABSOLUTE/PATH/the-office/hook.py" }] }],
       "Notification":     [{ "hooks": [{ "type": "command", "command": "python /ABSOLUTE/PATH/the-office/hook.py" }] }],
       "Stop":             [{ "hooks": [{ "type": "command", "command": "python /ABSOLUTE/PATH/the-office/hook.py" }] }],
       "SessionEnd":       [{ "hooks": [{ "type": "command", "command": "python /ABSOLUTE/PATH/the-office/hook.py" }] }]
     }
   }
   ```

   [`examples/settings.hooks.json`](examples/settings.hooks.json) is ready to copy. On Windows, use the full path to `python.exe` and escape the backslashes.

4. Open http://127.0.0.1:8741 and start a Claude Code session.

Hooks apply to sessions started after you add them. Restart any terminal that was already open.

## Teach it your team

The built-in rules are general. Yours are not: you know which folder owns what. Copy [`examples/team.md`](examples/team.md) to `team.md` next to `hook.py` and describe your setup in plain sentences:

```text
Areas. An agent started in a folder owns that work:
- api/     : the backend service and its tests.
- webapp/  : the customer-facing front end.

Who asks whom:
- Front-end work that needs a new endpoint: ask the api agent, do not edit the backend from webapp/.
- If no agent is in the area you need, start one there with `new`.

Shared ground:
- All agents share one git checkout. Do not switch branches while others are working.
```

Add the `ÉTAT` line rule (it is at the end of [`examples/team.md`](examples/team.md)) and the board no longer has to guess who waits for you.

Every session receives it at start, and again whenever the file changes, with its next prompt. That last rule matters more than it looks: several agents in one checkout will switch branches under each other unless told not to.

**Standing orders the harness enforces.** A rule an agent has to remember is a rule it will sometimes forget. For "when I say X, do Y", add a prompt trigger to `config.json`: when a prompt matches, the hook adds the line to that session's context right then, in every session, with no agent having to remember anything.

```json
"prompt_triggers": [
  {"match": "\\bgood job\\b",
   "say": "The operator said good job: commit your finished work now, your own files only, never git add -A."}
]
```

`match` is a case-insensitive regular expression. The prompt is matched inside the hook process and is not sent anywhere.

## Your own worker

Create `config.json` next to `office.py`:

```json
{
  "worker_cmd": ["python", "/path/to/my_worker.py"],
  "kinds": ["default", "cheap", "research"]
}
```

`kinds` are the labels offered in the task form; your worker decides what they mean (a model tier, a pipeline). The runner starts `worker_cmd` once per task:

- The task arrives as one JSON object on stdin: `id`, `ref`, `title`, `body`, `dir`, `kind`, `attempts`.
- Progress is optional, one line on stderr each time: `##office activity: reviewing`. It shows on the worker's desk.
- The outcome is the last such line on stdout: `##office result: {"status": "done", "summary": "..."}`. Status is `done`, `blocked` (a person has to look), `failed`, or `pending` (not now, try later, no attempt spent). Anything else in the object is kept as the receipt; `artifact_paths`, `unresolved_findings` and `run_dir` are displayed.
- With no result line, exit code 0 means done.
- With `"parallel"` above 1, several copies of your worker run at the same time, each on a task in a different folder. If yours cannot start right now, answer `pending`.

Without a `config.json`, the built-in worker runs `claude -p` and you can pass it extra arguments, such as a model or a permission mode, in `OFFICE_WORKER_ARGS`.

## How it works

| File | Role |
|---|---|
| `office.py` | The server. Keeps one row per session in SQLite, serves the board, reads conversations, stores messages, starts new agents. |
| `hook.py` | Runs on every Claude Code event. Reports it to the server, and prints the roster, the rules and any messages so Claude Code adds them to the session's context. |
| `agent.py` | The tool agents use to see and reach each other, and to queue tasks. |
| `runner.py` | Works through the task list: claims ready tasks, runs a worker for each, runs the task's check, records the outcome. |
| `tree.py` | Builds the family tree: departments from `departments.json`, one state per session, decisions numbered by urgency. |
| `transcripts.py` | Reads the end of a transcript safely: the title, the last answer, the `ÉTAT` line, the reply link. |
| `models.py` | Model routing table and the per-agent model log. |
| `manager.md` | The floor manager's rulebook. |
| `board.html` | The board. Polls the server every two seconds; one request at a time per endpoint. |

The parts worth knowing:

- **Titles** come from Claude Code: the name you gave the session (`--name`, `/rename`) first, otherwise the rolling title Claude Code writes into the transcript. Only the end of the file is read, so a 100 MB transcript costs milliseconds.
- **Conversations** are read from the end of a session's transcript file, on your machine, and only for a session whose own hook reported that file.
- **Presence** needs no cleanup. A session that goes silent while working turns idle after two minutes and leaves the board after an hour. A clean exit removes it at once.
- **Messages** wait in the server until the recipient collects them. At the end of a turn, the hook hands a waiting message back to Claude as a reason to keep going. That happens at most once per turn, so two agents cannot keep each other running forever.
- **New agents** start with `claude "<task>"` in a new terminal window. The task is passed as a single argument, never as shell text, and the new session does not inherit the per-session environment of whatever started it.
- **Tasks** live in the same SQLite file. Claiming one is a single transaction, so two workers never take the same task, and never two tasks whose folders overlap. The queue settles itself: a task out of attempts fails, a task whose dependency did not finish is blocked, and a task whose runner went silent for five minutes goes back in the queue.
- **The hook fails silent and fast.** If the server is not running, your sessions do not notice.

## What it costs, and what it cannot do

- **Tokens.** The briefing a session receives at start is about 400 tokens, plus about 40 per teammate, plus your `team.md`. After that it only receives the roster again when the team changes, and your `team.md` again only when you edit it. Agents that talk to each other spend what any Claude turn spends, on both sides.
- **A session costs what its startup loads.** Every worker, agent and manager is a Claude Code session, and a session begins by loading your model, plugins, MCP servers and settings. Measured on the author's machine, which has a lot of them, for the same one-word task:

  | Started with | Cost |
  |---|---|
  | the global defaults (largest model, everything loaded) | $0.84 |
  | `--model sonnet` | $0.19 |
  | `--model sonnet`, no MCP servers | $0.14 |
  | `--model sonnet`, no MCP servers, no user settings | $0.018 |

  So choose the model per role. In `config.json`, `agent_args` are added to every agent started from the board or with `agent.py new`, and `manager_args` to the manager, for example `"agent_args": ["--model", "sonnet"]`. The built-in task worker takes `OFFICE_WORKER_ARGS`.
- **Two kinds of employee, on purpose.** A task-runner worker is headless: with a strict engine it may have no shell at all. A check covers "prove it with a command". Work that needs a shell to be done at all (git, a deploy), a browser or back-and-forth goes to a live agent. The manager's rulebook makes that choice.
- **Parallel means different folders.** Two tasks in the same folder take turns, by design. A task given to a live agent with `--to` is not counted as holding its folder, so do not hand the runner a task in a folder a live agent is editing.
- **Parallel multiplies the spend.** Three workers at once use three times the tokens per minute, and reach a rate limit three times sooner. A worker that answers `pending` (not now) stops the run; the tasks stay queued.
- **An idle agent is not woken by `tell`.** A session sitting at its prompt has no hook running, so the message waits for its next prompt and its desk shows an unread badge. `tell` says so when it happens, so the sender does not wait for nothing. Recent Claude Code builds have their own `SendMessage` tool between sessions, which does wake an idle one, and the rules point agents to it. Otherwise the agent starts a new one.
- **Only hooked sessions are on the team.** A session started in a project without the hook is invisible to the others. Put the hook in `~/.claude/settings.json` to cover everything.
- **Claude Code counts the folder a session starts in as its project.** Approvals are kept per folder, so a session started in a sub-folder that was never used can sit at a first-run question (a new MCP server, folder trust) on your screen. New agents are therefore started in the folder whose settings hold the hook, or the nearest one above the folder you asked for, with that folder named in their task as the area to work in. Found the hard way: a manager started an agent in a sub-folder and waited for a session that was itself waiting for a keypress.
- **Tested on Windows.** The macOS and Linux launchers for new agents are written but have not been run. Everything else is plain Python. Reports are welcome.

## Privacy and safety

- The server listens on `127.0.0.1` only.
- The hook sends the event, the working directory, the tool name and the transcript path. It sends no prompt text unless you set `OFFICE_SEND_PROMPT=1`.
- Conversations and the "last asked" line in the roster are read from your transcript files by the local server. Your own sessions see each other's work. Any program on your machine that can reach localhost could ask the server the same thing, which is equally true of the transcript files themselves.
- Starting new sessions is off unless you pass `--allow-spawn`.
- The server answers the board and local programs only. A request that names another website as its origin, or reaches the server under another host name, is refused, so a page open in your browser cannot queue tasks or start agents behind your back.
- The runner executes only the check commands written in your `config.json`. A task names a check; it never carries a command.
- Remote access is off until you set `remote_host`. Then only that host name, through `tailscale serve` on your own tailnet, with the token, is accepted; a Funnel (public internet) request is always refused. Whoever holds the token and a device on your tailnet can read your conversations and start agents: keep it off chats and screenshots.

## Configuration

| Setting | Default | What it does |
|---|---|---|
| `--port` / `OFFICE_PORT` | `8741` | Port for the server, the hook and `agent.py`. |
| `--allow-spawn` / `OFFICE_ALLOW_SPAWN=1` | off | Let the board and agents start new sessions and run tasks. |
| `config.json` / `OFFICE_CONFIG` | none | `worker_cmd`, `kinds`, `parallel` (tasks at once, 1 to 8), `checks` (name to command), `agent_args`, `manager_args`, `permission_mode` (passed to every agent as `--permission-mode`, e.g. `auto`, so unattended agents do not stop at a prompt), `model_rules` (`[{"match": regex on folder + task, "model": ...}]`, first match replaces the `--model` of `agent_args`), `remote_host` (the tailnet name `tailscale serve` publishes the board under; enables token-protected access from your own devices), `manager_dir` (the folder the manager starts in), `prompt_triggers` (standing orders, see [Teach it your team](#teach-it-your-team)). A file that does not parse stops the runner rather than being ignored. |
| `OFFICE_WORKER_ARGS` | none | Extra arguments for the built-in `claude -p` worker. |
| `OFFICE_WORKER_TIMEOUT` | `3600` | Seconds before a worker is stopped. |
| `OFFICE_CHECK_TIMEOUT` | `900` | Seconds before a check command is stopped. |
| `OFFICE_TEAM_FILE` | `team.md` next to `hook.py` | Your own team rules. Re-sent to running sessions when it changes. |
| `OFFICE_DEPARTMENTS` | `departments.json` next to `office.py` | Owners, departments and posts of the tree. Read again when it changes, up to 1 MB; a department listed twice is kept once. Keep the real one out of git. |
| `OFFICE_BRIEF=0` | on | Do not tell sessions about their teammates. |
| `OFFICE_DB` | `./office.db` | Where the SQLite file lives. |
| `OFFICE_CLAUDE_BIN` | found on `PATH` | The `claude` executable used for new agents. |
| `OFFICE_TERMINAL` | `x-terminal-emulator` | Terminal used for new agents on Linux. |
| `OFFICE_SEND_PROMPT=1` | off | Hook forwards the start of the prompt, as a title until Claude Code has named the session. |

## Contributing

Issues and pull requests are welcome. The most useful thing right now is a report from macOS or Linux on whether **Nouvel agent** opens a terminal correctly.

The tests need nothing but Python and start no Claude session: `python -m unittest discover -s tests`.

## License

MIT, see [LICENSE](LICENSE). The typeface embedded in `board.html` is under the SIL Open Font License 1.1, see [licenses/OFL-Atkinson-Hyperlegible-Next.txt](licenses/OFL-Atkinson-Hyperlegible-Next.txt).

## Status for a manager, and remote access

- `python agent.py status` (or `GET /api/status`, `--json`) lists every agent: state, title, last ask, time in that state, last message.
- A session whose process is gone is dropped from the board at once (the hook reports the Claude pid).
- "Claude is waiting for your input" is the idle notice, shown as *waiting*, not *blocked*. Only a permission or question is *blocked*.
- From your phone: the server stays on 127.0.0.1; `tailscale serve --bg --https=443 http://127.0.0.1:8741` publishes it on your tailnet only (never Funnel). Set `remote_host` in config.json, then open `https://<host>/?token=<contents of office.token>` once per device. The page then keeps the token in a secure cookie for a year and drops it from the address bar. Without the token, or via Funnel, requests get 403. To lock every device out, replace `office.token` with a new random value. To get the link onto a phone without pasting it into a chat, show it on the computer as a QR code, or send it with Taildrop. `scripts/install_office_task.ps1` registers the logon task.

## Model routing

`config.json` `model_rules` is an ordered table of `{type, match, model, why}`; the first row whose regex matches the task text and folder decides the model, and the last row (`.*`) is the default. `agent.py new` prints `model: X (type: T, why: ...)` and accepts `--model M`; every agent and the built-in task worker is started with an explicit `--model`, never the operator's own default. The table lives in `scripts/set_model_table.py` (run it to write config.json). Results are logged one line per agent to `model_log.jsonl` (when it closes, or when a prompt trigger with `"verdict": "good_job"` fires), corrected with `agent.py models mark`, and summarised by `agent.py models report` (suggestions only).

## Closing finished agents (Windows)

A window started with `agent.py new` is closed once its agent has been "finished, waiting for you" for more than 20 minutes (`reaper_minutes`) and its last message does not end on a question or a pause. Windows opened any other way are never touched. `new --keep` opts out, `agent.py close <agent>` closes one now, `reaper_keep` in `config.json` lists names never to close, `reaper.log` records each closure and `agent.py resume <name>` reopens it.

Install the 10-minute task: `powershell -File scripts/install_reaper_task.ps1` (it uses `run_hidden.vbs`, see the script for the path).

## Second brain, a desktop widget (Windows)

One small window with two views. **Moi** is a tree of what waits between you and the floor manager: numbered questions, blockers, deadlines, open pull requests, closed agents, and the history of what is already settled. **Entreprise** shows your departments around the floor manager, each with its lead, its open agents, what waits and its pull requests. The window folds, becomes a side bar or a large view, or splits in two.

```
python -m venv .venv
.venv\Scripts\pip install -r requirements-widget.txt
copy examples\second_brain.json second_brain.json
.venv\Scripts\pythonw widget.py
```

Departments come from `departments.json`. `second_brain.json` (ignored by git) names the repositories to follow, the floor manager's conversation, the backup folder, and rules that attach folders, words and file paths to a department or to a topic inside it. What no rule matches is shown as "Non classé", never guessed.

- **The window.** Drag it by its top bar, anywhere but the buttons. Its place, format and view are kept for the next start, always whole inside a screen; the side bar keeps its own side. The pin button keeps it in front of the other windows or lets them pass: on by default for the small formats, off for the large one, which would hide the terminals it opens. Each of the two remembers your choice. On a screen narrower than 1000 points, such as a remote desktop on a phone, the large format becomes one enlarged column: the overview first, then one card at a time with a button to go back. When the screen changes size, the window follows, and returns to its place after. Opening the widget again brings the open one to the front. The top bar shows the date of the version that runs; when the files changed since the window was opened, it says to open it again. `widget.log` notes each move, and each start and stop, with the reason when Windows gives one.
- **Questions.** The hook records the question a floor manager's answer ends on. It closes only with a line `RÉPONDU : Q12 | the answer` from the floor manager, an answer sent from the widget and received, a click, or a fact read on GitHub (a question that only asks for a merge, once every pull request in it is merged or closed). `REPORTÉ : Q12 | 2030-01-31` hides it until then. After a start, a resume or a compaction the hook puts at most five open questions in the floor manager's context, server or not.
- **Answering.** Questions of every agent wait in one line. An agent stopped on a permission, or one that asks without an ÉTAT line, is counted there too; its card opens its window. A question leaves the count for "Questions dépassées" when you wrote in that conversation since, or when the agent asks something else. A message from another agent, a pause or "done" never removes it. Once you wrote in an agent's window after its question, its next ÉTAT line that asks something else or says FINI closes that question as replaced (`remplacee`). Never answered, a question stays open, even when a second one follows; never on a PAUSE, never an older one, never one you reopened. A replaced question is not a decision: it waits 14 days in "À vérifier, remplacées", where one click reopens it. "operator" in second_brain.json is the name agents use for you when they say they wait for you. A card shows the question, the agent's last answer, and Oui, Non and a field. The answer is typed into that session's own console, found by its process id, so it arrives as your own message; it always quotes the question. It leaves only when the session is at rest at its empty prompt and, for an agent, its last answer still ends on that question; until then the card says what it waits for. Answers to one session leave one at a time, in the order of your clicks. If a conversation is open in two windows, the one opened last gets the answer and the card says so. A permission prompt or a startup warning never gets a key, and a text you were writing there stays as it was. When the window shows one of the session's own sub-agents, nothing is typed either, because the answer would go to that agent; the card asks you to choose "main" there. The question closes once the conversation holds your answer. Sensitive subjects (money, deleting, sending, publishing, merging) ask for a Windows confirmation first. "C'est fait" tells the floor manager or the agent, with your comment; "Retirer de la liste" tells nobody and is never a yes. Answers that wait are held in memory: after a restart the text is still in the card, and you click again.
- **Adding items.** `agent.py echeance <date> <text>`, `agent.py rencontre <date|-> <text>`, `agent.py blocage <text> [--detail <what to do>]`; `agent.py questions` lists what is open.
- **The floor manager's button.** It brings its window forward when it is open, and otherwise resumes the same conversation with the same model and permission mode (a mode that skips permissions is not kept). It needs no server and does not open a second window.
- **Merging.** One button per pull request, then a native Windows confirmation, then `gh pr merge --match-head-commit` on the version shown. The confirmation says when this PC still has commits, changed files, new files or stashed work of that branch that GitHub does not have. It looks in the folders where agents worked and the repositories inside them, and says so when it found no copy or could not compare. It is a help, not a proof: work on an older version of the branch can escape it. An agent whose work or check is not finished keeps its pull request a draft, and a draft cannot be merged here. Off when checks fail or run, on a conflict, a draft or old data. When GitHub refuses because your `gh` token may not change workflows, the button becomes a link to the pull request. No server route, command or file can start a merge. No route of The Office, command or file can send an answer; only a phone that you paired can, with its own token (below). The limit: a program running under your Windows account can call `gh` itself, type into a console or imitate a click. Only a branch rule on GitHub or a separate account prevents that.
- **Backup.** With `backup_dir` set, one checked copy of `office.db` per day, the last 14 kept.

Optional, to open it when you sign in to Windows: `powershell -ExecutionPolicy Bypass -File scripts\install_widget_startup.ps1`. Undo it with `-Remove`. Run the script again if the folder moves.

## The second brain on an Android phone

A real home screen widget with two faces. **Moi** is a tree: each question waiting on you is a fruit, deadlines and open pull requests are branches. **Entreprise** is a brain: each department is a node, with its chief and its agents. The blue ground at the bottom shows the chosen question and why it was asked, the oldest one first; touch another fruit or node to change it. Everything opens inside the widget, in place of the drawing; only the fingerprint and writing panels sit over the home screen. The app in `android/` is separate, has no library, and talks only to your own PC over your own [Tailscale](https://tailscale.com) network.

Oui and Non show only when the whole question and its context fit on the widget; otherwise there is one **Lire et répondre** button, and the buttons come at the end of the text. A question that waits for words has only **Écrire**. The context is the end of the agent's message, before its last line, cleaned like the question; without one the widget says "Aucune explication jointe." Works in the 4 x 2 and 4 x 4 sizes, light and dark, up to font scale 1.3.

On the PC:

1. Put the PC's tailnet name in `second_brain.json`: `"phone": {"host": "<pc>.<tailnet>.ts.net:8445", "port": 8795}`. An empty host means off.
2. `powershell -File scripts\serve_phone.ps1` shows what would change; add `-Apply` to do it. It adds one HTTPS port to `tailscale serve`, on your tailnet only, and checks that your other ports did not move. `-Undo` removes it.
3. Open the widget again, large format, **Téléphone**, **Jumeler un téléphone**: it shows the address and a code, valid 10 minutes and once.

Build the app with JDK 17 and the Android SDK (platform 36). For your own signed version, write `android/keystore.properties` (`storeFile`, `storePassword`, `keyAlias`, `keyPassword`; ignored by git) and run `gradlew assembleRelease` in `android/`. Keep that key: an update signed with another one cannot replace the app. The phone needs Android 12 and a screen lock.

- **What the phone can do.** Read the cards, and answer one by its number. An answer joins the same waiting line as a click in the desktop widget, with the same checks, and is refused if the question changed, or was asked again, since the phone showed it. It cannot merge, start an agent, run a command or reach the rest of The Office.
- **Honest states.** "En attente", "envoyée", "reçue" and "échouée" come from the PC. If the PC does not confirm, the app says so and never shows the answer as sent; asking again cannot send it twice. With the PC off, the last cards stay with their time and "PC injoignable", and answering is off.
- **Keys.** Pairing gives two tokens, kept encrypted by the Android Keystore. The one that reads works while the phone is locked, so the widget can refresh. The one that answers needs your fingerprint, face or PIN each time. The PC keeps only their hashes. One phone at a time; **Retirer ce téléphone** takes effect at once and takes back its answers that have not left yet. No Claude or GitHub login is on the phone.
- **Lock screen.** The widget asks never to be shown there. The cards are left out of backups, and out of the preview in the list of recent apps from Android 13.
- **Refresh.** Android lets an app work in the background at most every 15 minutes, and often later when the phone sleeps. The button on the widget and opening the app read at once. On a Samsung, add the app to Settings, Device care, Battery, Background usage limits, Never sleeping apps, or the refresh may stop after a few days without opening it. There is no notification in this version.
- **After "Forcer l'arrêt".** Android greys the widget out and keeps the app asleep until something wakes it; that grey square comes from the system and cannot be avoided. The first touch wakes the app and draws the widget again within a second; the next touch acts.
- **The limit.** As for the desktop widget, a program running under your Windows account is not kept out: it could rewrite `phone.json` or take the local port before the widget does.
