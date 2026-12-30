#!/usr/bin/env python3
"""Check for handback renders that are ready to publish.

Exit 0: handled, including a JSON Stop block. Exit 1: check failed; Stop allowed.
Exit 2: invalid arguments, or input/output failure in another command.
"""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile


TOOLS = tuple("mcp__claude-artifacts__" + name
              for name in ("publish_files", "publish_version", "edit_version"))


def objects(value):
    if isinstance(value, str):
        try:
            yield from objects(json.loads(value))
        except (ValueError, RecursionError):
            return
    elif isinstance(value, dict):
        yield value
        for child in value.values():
            yield from objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from objects(child)


def load(path):
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return value


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     delete=False) as pending:
        temporary = Path(pending.name)
        try:
            json.dump(value, pending, indent=2)
            pending.write("\n")
            pending.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def configuration(path):
    config = load(path)
    if not isinstance(config.get("root"), str) or not Path(config["root"]).is_absolute():
        raise ValueError("config root must be an absolute project path")
    if not isinstance(config.get("session_id"), str) or not config["session_id"].strip():
        raise ValueError("config session_id must name the owning harness session")
    pages = config.get("pages")
    if not isinstance(pages, dict) or not pages:
        raise ValueError("config pages must map artifact slugs to labels and files")
    for slug, page in pages.items():
        if not slug or not isinstance(page, dict) or not isinstance(page.get("label"), str):
            raise ValueError("each page needs an artifact slug and label")
        files = page.get("files")
        if not isinstance(files, list) or not files or any(
                not isinstance(name, str) or not name for name in files):
            raise ValueError(f"{slug}: files must be a nonempty list of paths")
    return config


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def file_digests(root, files):
    return {name: digest(root / name) for name in files}


def running(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def session_config(event):
    session = event.get("session_id")
    if not isinstance(session, str) or not session or any(
            char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for char in session):
        return None
    return Path.home() / ".cache/handback-tracker/publish-guard" / (session + ".json")


def arguments():
    parser = argparse.ArgumentParser(description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog="""
User-level hooks (Python 3, macOS or Linux; deploy once, preserving local hooks):
  PostToolUse: python3 -B /absolute/publish-guard.py record
    matcher: mcp__claude-artifacts__publish_files|mcp__claude-artifacts__publish_version|mcp__claude-artifacts__edit_version
  Stop: python3 -B /absolute/publish-guard.py check

Owning session setup:
  With the user-level PostToolUse record and Stop check hooks deployed, write:
    ~/.cache/handback-tracker/publish-guard/<session_id>.json
    {"root": "/absolute/project", "session_id": "harness-session-id",
     "pages": {"artifact-slug": {"label": "tracker",
                               "files": ["docs/superpowers/handback/page.html"]}}}
  Register every uploaded local file, including assets, and each owned work map.
  Paths in files are absolute or relative to root. Session IDs use letters,
  digits, hyphens, or underscores. Hooks read event JSON from stdin and find the
  config by session_id, independently of the current directory or profile.
  Each owning session creates its own config. Deploy the hooks once per machine.
  To mark a checked render and its assets ready, run the following command.
  python3 -B /absolute/publish-guard.py --config ~/.cache/handback-tracker/publish-guard/SESSION_ID.json mark-ready artifact-slug
  Repeat after checking a new render. A ready mark applies while every registered
  file matches its saved hash. Publish the checked files before editing them again.
  Verify a ready unpublished sample blocks, a draft allows Stop, and the harness
  invokes the user-level hooks. For migration, then remove project hooks naming the
  trial script, keeping sibling hooks and other settings. Delete the trial script.
  Delete the config when the session stops owning its pages.

Worker ownership (any local harness, before its worker writes the page):
  python3 /absolute/publish-guard.py --config ~/.cache/handback-tracker/publish-guard/SESSION_ID.json worker-start artifact-slug --pid WORKER_PID
  After completion, use worker-stop artifact-slug with the same config.
  Only that artifact is suppressed while the PID lives; exited workers do not
  suppress Stop. Register the local supervising PID for a remote worker.

Other harnesses may call record/check with the same event fields. Both act only
when event.session_id matches config.session_id.
--config selects an explicit path for other harnesses, mark-ready, and worker commands.
State lives beside the config as <config stem>.state.json, with a lock.
Only a ready render awaiting its first publication or republish blocks Stop.
stop_hook_active: true allows the retry.
An absent config makes both hooks exit quietly; other check errors report exit 1
without blocking Stop.
Only rendered files are checked. record hashes files after publication succeeds;
finish edits before publishing so those bytes match the upload.
""")
    parser.add_argument("--config", type=Path)
    commands = parser.add_subparsers(dest="mode", required=True)
    for mode in ("record", "check"):
        commands.add_parser(mode, help="read hook event JSON from stdin")
    for mode, help_text in (
        ("mark-ready", "mark the checked files ready to publish"),
        ("worker-start", "set an artifact's owning worker"),
        ("worker-stop", "clear an artifact's owning worker"),
    ):
        artifact_command = commands.add_parser(mode, help=help_text)
        artifact_command.add_argument("artifact")
        if mode == "worker-start":
            artifact_command.add_argument("--pid", type=int, required=True)
    args = parser.parse_args()
    if args.mode not in ("record", "check") and args.config is None:
        parser.error(f"{args.mode} requires --config")
    return args


def main(args):
    event = json.load(sys.stdin) if args.mode in ("record", "check") else {}
    if not isinstance(event, dict):
        raise ValueError("hook event must be an object")
    if args.mode == "check" and event.get("stop_hook_active") is True:
        return
    config_path = args.config or session_config(event)
    if config_path is None:
        return
    config_path = config_path.resolve()
    if args.mode in ("record", "check") and not config_path.exists():
        return
    config = configuration(config_path)
    if args.mode in ("record", "check") and event.get("session_id") != config["session_id"]:
        return
    if args.mode == "record":
        if event.get("tool_name") not in TOOLS:
            return
        results = list(objects(event.get("tool_response")))
        if not results or any(obj.get("isError") is True or obj.get("success") is False
                              or obj.get("error") for obj in results):
            return
        slugs = {obj[key] for obj in [*objects(event.get("tool_input")), *results]
                 for key in ("slug", "artifact_slug", "artifact_id")
                 if isinstance(obj.get(key), str) and obj[key] in config["pages"]}
        if not slugs:
            return
    elif args.mode != "check":
        if args.artifact not in config["pages"]:
            raise ValueError("artifact is not registered")
        if args.mode == "worker-start" and args.pid <= 0:
            raise ValueError("worker PID must be positive")

    state_path = config_path.with_suffix(".state.json")
    root = Path(config["root"])
    with state_path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = load(state_path) if state_path.exists() else {}
        published = state.setdefault("published", {})
        ready = state.setdefault("ready", {})
        workers = state.setdefault("workers", {})
        if args.mode == "record":
            for slug in slugs:
                published[slug] = file_digests(root, config["pages"][slug]["files"])
        elif args.mode == "mark-ready":
            ready[args.artifact] = file_digests(root, config["pages"][args.artifact]["files"])
        elif args.mode == "worker-start":
            workers[args.artifact] = args.pid
        elif args.mode == "worker-stop":
            workers.pop(args.artifact, None)
        else:
            reasons = []
            for slug, page in config["pages"].items():
                if slug not in ready or (slug in workers and running(workers[slug])):
                    continue
                try:
                    current = file_digests(root, page["files"])
                except FileNotFoundError:
                    continue
                if current != ready[slug]:
                    continue
                if slug not in published:
                    reasons.append(f"Publish the {page['label']}: the checked render has not been published.")
                    continue
                for name, hash_value in current.items():
                    if hash_value != published[slug].get(name):
                        reasons.append(f"Republish the {page['label']}: {name} changed since its last publish.")
            if reasons:
                print(json.dumps({"decision": "block", "reason": "\n".join(reasons)}))
            return
        save(state_path, state)


if __name__ == "__main__":
    args = arguments()
    try:
        main(args)
    except (OSError, ValueError) as error:
        print(f"publish-guard: {error}", file=sys.stderr)
        sys.exit(1 if args.mode == "check" else 2)
