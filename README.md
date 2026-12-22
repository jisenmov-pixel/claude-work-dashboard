# Work status dashboard

A small local web page that shows three things on one screen:

- **Current work**: your Claude Code sessions. Busy ones appear as running machines, and ones active in the last 24 hours as resting machines.
- **Upload queue**: videos listed in a Markdown table, drawn as boxes on a conveyor belt. Click a box to play its video.
- **Goals**: progress tanks, one per JSON file.

The page refreshes every 3 seconds. The interface is in Korean.

This is an unofficial project and is not affiliated with Anthropic.

## Requirements

- macOS (the only platform it was written for and tested on)
- Python 3.9 or later, with no extra packages
- Claude Code, for the current work section. The other two sections work without it.

## Run

```sh
python3 server.py
```

Open <http://localhost:8765>. Until you create `config.json`, the server uses `config.example.json`, which points to the made-up queue and goals in `examples/`. The current work section reads your real local sessions even then, so check the page before you share a screenshot.

The example queue names videos that are not included. To try playback, put an MP4 at `examples/videos/ep04.mp4` and click box 4.

## Configure

```sh
cp config.example.json config.json
```

Edit `config.json`, then restart the server. Git ignores this file. `~` works in every path, and relative paths start from the folder that holds the config file.

| Key | Meaning |
|---|---|
| `port` | Port to listen on |
| `queue_file` | Markdown file that holds the upload queue table |
| `video_dir` | Folder that holds the videos. Files outside it are never served. |
| `goals_dir` | Folder of goal JSON files. `goals/` is already ignored by Git. |
| `claude_app_sessions_dir` | Session files of the Claude desktop app |
| `claude_home` | Claude Code data folder, normally `~/.claude` |
| `allow_commands` | Lets goal files run shell commands. Off by default. |

Two environment variables override the file: `DASHBOARD_CONFIG` (path to another config file) and `DASHBOARD_PORT`.

### Upload queue

The table needs the columns `편` (title), `게시 승인` (approval) and `게시일` (publish date). `영상 파일` (video file) is optional and holds a path in backticks, relative to `video_dir`. Other columns are ignored. See `examples/queue.md`.

| Row | Shown as |
|---|---|
| `게시일` is filled in | Counted as published |
| Title contains `(보류)`, or approval starts with `보류` | On hold |
| Approval is empty | Waiting for approval |
| Approval starts with `자동 통과` | Passed automatic checks, still waiting for approval |
| Approval has any other text | Approved |

A number followed by `화` or `편` in the title, such as `3화`, is printed on the box. Videos can be `.mp4`, `.m4v` or `.mov`.

### Goals

Each `.json` file in `goals_dir` is one goal. Its progress is the weighted average of its steps. Changes appear without a restart. A goal at 100% disappears one hour after its file was last changed, but the file stays.

| Step `type` | Progress comes from |
|---|---|
| `manual` | `pct`, from 0 to 100 |
| `checklist` | Share of `items` with `"done": true` |
| `file` | 100 if `path` exists |
| `count` | Number of files in `dir` that match `pattern`, against `target` |
| `size_gb` | Size of `dir`, against `target` |
| `command` | A number printed by the shell command `cmd`. Needs `allow_commands`. |

Relative paths inside goal files start from the folder that holds `server.py`. The comment at the top of `server.py` lists the optional fields.

To change a value from the terminal, give the goal file name, the step number (or `-` for the goal itself), the field and the value:

```sh
python3 set.py sample-video 2 pct 60
```

## Security

- The server listens on `127.0.0.1` only and rejects requests whose `Host` is not `localhost` or `127.0.0.1`. It has no login, so any program or user on the same computer can read the page. Do not put it behind a proxy or tunnel.
- Only videos that are listed in the queue and located inside `video_dir` are served.
- With `allow_commands` on, anyone who can write to `goals_dir` can run shell commands as you. The commands run each time the page refreshes. Turn it on only for goal files you wrote or have read.

## Limitations

The current work section depends on **undocumented internal files** of Claude Code and the Claude desktop app. An update can change them without notice, and the section may then be empty, wrong, or show `읽지 못함` (could not read). It reads:

- session title, last activity and archived state from the desktop app's session files
- process ID, start time, name and status from `~/.claude/sessions/*.json`
- only the modification times of subagent logs under `~/.claude/projects`

It does not open conversation transcripts, change any Claude file, or send data anywhere.

## License

MIT. See [LICENSE](LICENSE).
