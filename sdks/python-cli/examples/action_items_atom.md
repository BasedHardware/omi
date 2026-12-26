# Publish Omi Action Items as an Atom Syndication Feed (.atom)

Use this recipe to follow your Omi task backlog in a feed reader: it turns one or more
`action-item list` exports into a single Atom 1.0 file that NetNewsWire, Thunderbird, or any
other local desktop reader can subscribe to over a `file://` path. Feedly, Slack RSS, and other
hosted services can follow the feed only at a publicly reachable `http(s)` URL; they cannot
subscribe to a `file://` path or to a server that is only reachable on your machine. Each action
item becomes a feed entry with completion status, due dates, timestamps, and an HTML content card.

---

## Prerequisites

You need Python 3.10+ and an authenticated `omi-cli` installed:

```sh
pip install omi-cli
omi auth login
```

Export your action items (up to 200 items per batch):

```sh
omi --json action-item list --limit 200 > tasks.json
```

Verify that the export file was populated before running the converter. This is one page; to retrieve more,
re-run with `--offset 200` (and so on) into separate files (e.g. `p1.json p2.json`) and pass them together.
The converter deduplicates items by their ID.

---

## Quickstart

### 1. Direct Pipeline Stream (Stdout)

Generate the Atom feed directly from the CLI output stream into stdout:

```sh
set -o pipefail
omi --json action-item list --limit 200 | python action_items_to_atom.py -
```

### 2. Export to a Feed File

Write the Atom XML feed to a standalone file:

```sh
python action_items_to_atom.py tasks.json -o ~/Feeds/omi_tasks.atom
```

### 3. Filter to Open Tasks Only

Generate a feed containing only open, uncompleted action items:

```sh
python action_items_to_atom.py tasks.json --status open -o ~/Feeds/pending_tasks.atom
```

### 4. Custom Feed Title

Set a custom feed title for your reader:

```sh
python action_items_to_atom.py tasks.json --title "Work Backlog" -o ~/Feeds/work.atom
```

---

## CLI Options

| Option | Flag | Description | Default |
| :--- | :--- | :--- | :--- |
| `inputs` | Positional | One or more JSON export files, or `-` for stdin | *(Required)* |
| `--output` | `-o` | Destination Atom XML file path | `stdout` |
| `--status` | `--status` | Filter items: `all`, `open`, or `completed` | `all` |
| `--title` | `--title` | Custom Atom feed title | `"Omi Action Items"` |
| `--overwrite` | `--overwrite` | Allow overwriting existing destination files | `False` |

---

## Feed Output Preview

The entry `<updated>` stamp is the item's `updated_at`, or `created_at` when `updated_at` is
missing. It is not the due time. This input:

```json
[
  {
    "id": "act_02_overdue",
    "description": "Fix memory leak in background worker",
    "completed": false,
    "due_at": "2026-10-01T10:00:00Z",
    "created_at": "2026-09-28T09:00:00Z"
  }
]
```

produces:

```xml
<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Omi Action Items</title>
  <id>urn:omi:action-items</id>
  <updated>2026-09-28T09:00:00Z</updated>
  <author>
    <name>Omi</name>
  </author>
  <generator uri="https://github.com/BasedHardware/omi">omi-cli action_items_to_atom.py</generator>
  <entry>
    <title>[OPEN] Fix memory leak in background worker</title>
    <id>urn:omi:action-item:act_02_overdue</id>
    <updated>2026-09-28T09:00:00Z</updated>
    <published>2026-09-28T09:00:00Z</published>
    <category term="open" label="Open"/>
    <summary type="text">Status: Open · Due: 2026-10-01 10:00 UTC · Created: 2026-09-28</summary>
    <content type="html">&lt;p&gt;&lt;strong&gt;Fix memory leak in background worker&lt;/strong&gt;&lt;/p&gt;&lt;p&gt;Status: Open · Due: 2026-10-01 10:00 UTC · Created: 2026-09-28&lt;/p&gt;</content>
  </entry>
</feed>
```

---

## Integration Workflows

### NetNewsWire local subscription

1. Generate your feed into a local folder:
   ```sh
   python action_items_to_atom.py tasks.json --overwrite -o ~/.local/share/feeds/omi_tasks.atom
   ```
2. In NetNewsWire or another desktop feed reader, choose **File > New Web Feed...** and enter:
   `file:///home/user/.local/share/feeds/omi_tasks.atom`
3. Whenever you re-run the export, the reader will highlight new tasks and completed items.

Hosted readers such as Feedly need the same file served at an `http(s)` URL they can reach.
Treat the feed as private data: it lists task descriptions and conversation IDs.

---

## Design Principles

- **Zero Third-Party Dependencies**: Pure Python standard library (`xml.sax.saxutils`, `json`, `datetime`, `pathlib`).
- **RFC 4287 & RFC 3339 Compliant**: Full XML syndication conformance with normalized UTC timestamps.
- **Control Character Filtering**: Automatically drops unencodable C0 control codes and lone surrogates.
- **Safe POSIX Permissions**: Creates files using default umask (`0644`) rather than restricted tempfile modes.
- **Atomic File Operations**: Uses temporary file replacement when `--overwrite` is specified.
- **Piped Stream Hygiene**: Native `BrokenPipeError` signal handling for commands like `| head`.
