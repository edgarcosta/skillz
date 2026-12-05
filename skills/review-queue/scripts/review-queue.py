#!/usr/bin/env python3
"""Mechanical queue steps; subcommands after start take a saved run directory.
Exit: 0 success, 1 moved head, 2 incomplete audit, input, or external command failure.
Only apply, run by the maintainer, pushes, posts, approves, or merges.
"""
import argparse
from collections import Counter
import datetime
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

ROUTINE = "pr-review-routine"
LIMIT = 200
FIELDS = ("number,title,author,isDraft,headRefOid,headRefName,headRepository,"
          "headRepositoryOwner,maintainerCanModify,updatedAt,baseRefName,state")
OUTCOMES = ("clean", "commit", "comment", "request-changes", "escalate", "ping", "failed")


class Usage(Exception):
    """Exit 2."""


class Moved(Exception):
    """Exit 1: the pull request's head is no longer the audited one."""


def sh(cmd, cwd=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise Usage("%s failed: %s" % (" ".join(cmd), r.stderr.strip()))
    return r.stdout


def git(repo, *args):
    return sh(["git", "-C", str(repo)] + list(args))


def require_worktree(path):
    """A plain directory inside the main checkout, or a symlink to it, resolves
    to the main checkout, so every git call there would land on it."""
    r = subprocess.run(["git", "-C", str(path), "rev-parse", "--path-format=absolute",
                        "--show-toplevel", "--git-dir", "--git-common-dir"], capture_output=True, text=True)
    top, git_dir, common = (r.stdout.splitlines() + ["", "", ""])[:3]
    if r.returncode != 0 or Path(top).resolve() != Path(path).resolve() or git_dir == common:
        raise Usage("%s exists but is not a linked git worktree; move it aside" % path)
    if git(path, "status", "--porcelain", "--untracked-files=no").strip():
        raise Usage("%s has uncommitted changes to tracked files" % path)


def has_commit(repo, sha):
    return subprocess.run(["git", "-C", str(repo), "cat-file", "-e", sha + "^{commit}"],
                          capture_output=True).returncode == 0


def load_run(run_dir):
    p = Path(run_dir) / "run.json"
    if not p.is_file():
        raise Usage("not a run directory (no run.json): %s" % run_dir)
    return json.loads(p.read_text())


def save_run(run):
    (Path(run["run_dir"]) / "run.json").write_text(json.dumps(run, indent=2) + "\n")


def load_plan(run):
    p = Path(run["run_dir"]) / "plan.json"
    if not p.is_file():
        raise Usage("no plan.json in %s; run plan first" % run["run_dir"])
    return json.loads(p.read_text())


def planned(run, number):
    plan = load_plan(run)
    for pr in plan["audit"] + plan.get("prepared", []):
        if pr["number"] == number:
            return pr
    raise Usage("pull request %d is not in this run's audit list" % number)


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def bd(run, *args):
    return sh(["bd", "-C", run["checkout"], "--actor", run["actor"], *args])


def bead(run, pr):
    rows = json.loads(bd(run, "show", pr["bead"], "--json"))
    return rows[0] if isinstance(rows, list) else rows


def metadata_update(run, pr, values, *extra):
    args = ["update", pr["bead"], *extra]
    for key, value in values.items():
        if value is None:
            args += ["--unset-metadata", key]
        else:
            args += ["--set-metadata", key + "=" + (value if isinstance(value, str) else json.dumps(value))]
    bd(run, *args)


def owned(run, pr):
    b = bead(run, pr)
    if b.get("assignee") != run["actor"]:
        raise Usage("claim is not held by this run")
    return b


def release(run, pr, *extra):
    if bead(run, pr).get("assignee") == run["actor"]:
        bd(run, "update", pr["bead"], "--assignee", "", "--status", "open", *extra)


def fix_worktree_path(run, number):
    return Path(run["worktree"]) / "_worktrees" / ("pr-%d" % number)


def fix_branch(number):
    return "fix/review-queue-pr-%d" % number


def check_fix(run, pr):
    """The fix is exactly one commit on top of the audited head."""
    if not pr["can_commit"]:
        raise Usage("pull request %d cannot take a commit: %s" % (pr["number"], pr["comment_only"]))
    branch = fix_branch(pr["number"])
    checkout = run["checkout"]
    if subprocess.run(["git", "-C", checkout, "rev-parse", "--verify", "-q", branch],
                      capture_output=True).returncode != 0:
        raise Usage("no fix branch %s; run fix-worktree and commit there" % branch)
    count = git(checkout, "rev-list", "--count", "%s..%s" % (pr["head"], branch)).strip()
    parent = git(checkout, "rev-parse", branch + "^").strip()
    if count != "1" or parent != pr["head"]:
        raise Usage("%s must hold exactly one commit on top of %s (found %s)" % (branch, pr["head"], count))


def cmd_start(a):
    checkout = Path(a.checkout).resolve()
    wt = checkout / "_worktrees" / ROUTINE
    ref = "%s/%s" % (a.remote, a.branch)
    git(checkout, "fetch", a.remote)
    if wt.exists():
        require_worktree(wt)
        git(wt, "checkout", "--detach", ref)
    else:
        git(checkout, "worktree", "add", "--detach", str(wt), ref)
    state = wt / "docs" / "superpowers" / "pr-review"
    date = a.date or datetime.date.today().isoformat()
    name, k = date, 1
    while (state / name).exists():
        k += 1
        name = "%s-%d" % (date, k)
    rd = state / name
    rd.mkdir(parents=True)
    run = {
        "repo": a.repo, "checkout": str(checkout), "worktree": str(wt),
        "remote": a.remote, "branch": a.branch,
        "base": git(wt, "rev-parse", "HEAD").strip(),
        "comment_only": a.comment_only, "date": date, "wave": "review-queue-" + name,
        "state_dir": str(state), "run_dir": str(rd),
        "only": [], "actor": "review-queue:" + name,
        "bead_prefix": a.bead_prefix, "owner_label": a.owner_label,
    }
    save_run(run)
    print(json.dumps({k: run[k] for k in ("run_dir", "wave", "worktree")}, indent=2))
    return 0


def cmd_queue(a):
    run = load_run(a.run_dir)
    out = sh(["gh", "pr", "list", "--repo", run["repo"], "--state", "open",
               "--search", "review-requested:@me", "--limit", str(LIMIT), "--json", FIELDS])
    prs = {pr["number"]: pr for pr in json.loads(out)}
    existing = json.loads(bd(run, "list", "--label", "pr-review", "--status",
                             "open,in_progress,blocked,deferred", "--limit", "0", "--json"))
    for item in existing:
        n = (item.get("metadata") or {}).get("pr_number")
        if n is None and item["id"].startswith(run["bead_prefix"] + "-"):
            n = int(item["id"].rsplit("-", 1)[1])
        if n is not None and int(n) not in prs:
            prs[int(n)] = json.loads(sh(["gh", "pr", "view", str(n), "--repo", run["repo"], "--json", FIELDS]))
    prs = list(prs.values())
    (Path(run["run_dir"]) / "queue.json").write_text(json.dumps(prs, indent=2) + "\n")
    run["only"] = sorted(set(a.numbers))
    save_run(run)
    if len(prs) >= LIMIT:
        print("warning: the queue hit the %d-PR limit and may be cut short" % LIMIT, file=sys.stderr)
    print("%d open pull requests request your review" % len(prs))
    return 0


def author_replied(run, pr, since):
    for endpoint in ("issues/%d/comments", "pulls/%d/reviews"):
        pages = json.loads(sh(["gh", "api", "--paginate", "--slurp",
                               "repos/%s/" % run["repo"] + endpoint % pr["number"]]))
        for row in [row for page in pages for row in page]:
            if (row.get("user", {}).get("login", "").lower() == pr["author"].lower()
                    and (row.get("submitted_at") or row.get("created_at", "")) > since):
                return True
    return False


def cmd_plan(a):
    run = load_run(a.run_dir)
    rd = Path(run["run_dir"])
    queue = json.loads((rd / "queue.json").read_text())
    existing = {b["id"]: b for b in json.loads(bd(run, "list", "--label", "pr-review", "--all", "--limit", "0", "--json"))}
    blocked = {x.lower() for x in run["comment_only"]}
    audit, skipped = [], []
    for raw in sorted(queue, key=lambda p: p["updatedAt"], reverse=True):
        n = raw["number"]
        if run["only"] and n not in run["only"]:
            continue
        bid = "%s-%d" % (run["bead_prefix"], n)
        pr = dict(number=n, title=raw["title"], author=raw["author"]["login"],
                  head=raw["headRefOid"], head_branch=raw["headRefName"],
                  base_branch=raw["baseRefName"], is_draft=raw["isDraft"], bead=bid)
        if bid not in existing:
            bd(run, "create", "--id", bid, "--title", "Review PR #%d: %s" % (n, pr["title"]),
               "--external-ref", "gh-%d" % n, "--labels", "pr-review", "--metadata",
               json.dumps({"pr_number": n}))
        b = bead(run, pr)
        m = b.get("metadata") or {}
        reason = ""
        if raw.get("state", "OPEN") != "OPEN":
            bd(run, "close", bid)
            reason = "pull request closed or merged"
        elif b.get("assignee") and b["assignee"] != run["actor"]:
            reason = "held by %s since %s" % (b["assignee"], b.get("updated_at", "unknown"))
        elif run["owner_label"] in b.get("labels", []):
            reason = "escalated, waiting for the maintainer"
        elif (m.get("pr_draft_head") and pr["head"] in (m.get("pr_draft_head"), m.get("pr_fix_head"))
              and m.get("pr_draft_base", pr["base_branch"]) == pr["base_branch"]):
            reason = "handback pending: %s" % m.get("pr_draft_run", "unknown run")
        else:
            changed = (m.get("pr_head") != pr["head"] or m.get("pr_base") != pr["base_branch"])
            replied = not changed and author_replied(run, pr, m.get("pr_handled_at", ""))
            if changed or replied:
                action = "audit"
            elif b.get("defer_until") and b["defer_until"] <= now():
                action = "ping"
            else:
                reason = "handled at this head"
        if reason:
            skipped.append(dict(number=n, title=pr["title"], reason=reason))
            continue
        owner = (raw.get("headRepositoryOwner") or {}).get("login")
        repo = (raw.get("headRepository") or {}).get("name")
        why = ("comment-only author" if pr["author"].lower() in blocked else
               "maintainer edits disabled" if not raw["maintainerCanModify"] else
               "head repository gone" if not (owner and repo) else
               "stacked pull request" if pr["base_branch"] != run["branch"] else "")
        pr.update(fork="%s/%s" % (owner, repo) if owner and repo else "",
                  can_commit=not why, comment_only=why, action=action)
        if b.get("status") == "deferred":
            bd(run, "update", bid, "--defer", "", "--status", "open")
        claim = subprocess.run(["bd", "-C", run["checkout"], "--actor", run["actor"],
                                "update", bid, "--claim"], capture_output=True, text=True)
        if claim.returncode:
            # A competing claimant is expected; database failures must still surface.
            holder = bead(run, pr).get("assignee")
            if not holder or holder == run["actor"]:
                raise Usage(claim.stderr.strip())
            skipped.append(dict(number=n, title=pr["title"], reason="held by " + holder))
            continue
        if action == "audit":
            metadata_update(run, pr, {"pr_draft_head": None, "pr_draft_run": None}, "--defer", "")
        audit.append(pr)
    for n in run["only"]:
        if not any(p["number"] == n for p in queue):
            skipped.append(dict(number=n, title="", reason="not in the review queue"))
    previous = load_plan(run) if (rd / "plan.json").is_file() else {}
    prepared = {pr["number"]: pr for pr in previous.get("prepared", []) + previous.get("audit", [])}
    prepared.update({pr["number"]: pr for pr in audit})
    (rd / "plan.json").write_text(json.dumps(dict(audit=audit, skipped=skipped,
                                                  prepared=list(prepared.values())), indent=2) + "\n")
    print(json.dumps(dict(audit=audit, skipped=skipped), indent=2))
    return 0


def cmd_prompt(a):
    run = load_run(a.run_dir)
    pr = planned(run, a.number)
    rd = Path(run["run_dir"])
    print("Run the audit-changes skill on pull request #%d of %s at head %s, working in %s. "
          "Write the final report to %s and keep the audit's intermediate files under %s/."
          % (pr["number"], run["repo"], pr["head"], run["worktree"],
             rd / ("pr-%d.md" % pr["number"]), rd / ("pr-%d" % pr["number"])))
    return 0


def cmd_fix_worktree(a):
    run = load_run(a.run_dir)
    pr = planned(run, a.number)
    if not pr["can_commit"]:
        raise Usage("pull request %d cannot take a commit: %s" % (pr["number"], pr["comment_only"]))
    checkout, head = run["checkout"], pr["head"]
    if not has_commit(checkout, head):
        git(checkout, "fetch", run["remote"], "pull/%d/head" % pr["number"])
        if not has_commit(checkout, head):
            raise Moved("head %s of pull request %d is no longer fetchable" % (head, pr["number"]))
    path, branch = fix_worktree_path(run, pr["number"]), fix_branch(pr["number"])
    if path.exists():
        require_worktree(path)
        if git(path, "rev-parse", "HEAD").strip() != head:
            raise Usage("fix worktree already contains work; inspect it before resuming")
    else:
        git(checkout, "worktree", "add", "-b", branch, str(path), head)
    print(json.dumps({"path": str(path), "branch": branch, "head": head}, indent=2))
    return 0


def outcome_files(run, pr, outcome):
    rd = Path(run["run_dir"])
    report = rd / ("pr-%d.md" % pr["number"])
    comment = rd / ("pr-%d-comment.md" % pr["number"])
    if not report.is_file() and outcome != "ping":
        raise Usage("no audit report at %s" % report)
    if outcome in ("commit", "comment", "request-changes", "ping") and not comment.is_file():
        raise Usage("no draft review at %s" % comment)
    if outcome == "commit":
        check_fix(run, pr)
    return report, comment


def audit_evidence(run, pr):
    path = Path(run["run_dir"]) / ("pr-%d-audit.json" % pr["number"])
    if not path.is_file():
        raise Usage("missing audit evidence: %s" % path)
    evidence = json.loads(path.read_text())
    if evidence.get("head") != pr["head"]:
        raise Usage("audit evidence belongs to a different head")
    finders = evidence.get("finders", {})
    if not any(v == "complete" for v in finders.values()):
        raise Usage("every finder failed; audit remains pending")
    return evidence


def complete_coverage(evidence):
    required = {"compliance-1", "compliance-2", "diff-first", "correctness"}
    if evidence.get("math_triggered"):
        required.add("math-finder")
    return (not evidence.get("gaps") and evidence.get("correctness_top") is True
            and all(evidence.get("finders", {}).get(k) == "complete" for k in required))


def eligible(run, pr):
    """Accept a conservative subset of editorial comment edits; uncertainty needs a look."""
    if pr["is_draft"] or pr["base_branch"] != run["branch"]:
        return False
    checkout = run["checkout"]
    base = git(checkout, "merge-base", run["base"], pr["head"]).strip()
    paths = git(checkout, "diff", "--name-status", base, pr["head"]).splitlines()
    if not paths:
        return False
    pattern = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*.*?\*/', re.S)
    safe_words = {"a", "an", "the", "this", "is", "are", "was", "were", "and", "or", "of", "to", "in",
                  "for", "with", "on", "at", "it", "its", "be", "by", "as", "from", "todo", "fixme",
                  "comment", "comments", "typo", "typos", "spelling", "format", "formatting", "style"}
    for row in paths:
        status, path = row.split("\t", 1)
        if status != "M" or Path(path).suffix not in (".m", ".c", ".h"):
            return False
        comments = []
        code = []
        for ref in (base, pr["head"]):
            text = git(checkout, "show", "%s:%s" % (ref, path))
            found = []
            def strip(match):
                token = match.group()
                if token.startswith(("//", "/*")):
                    found.append(token)
                    return " "
                return token
            code.append(pattern.sub(strip, text))
            comments.append(found)
        if code[0] != code[1]:
            return False
        # Unchanged mathematical comments elsewhere in a file do not affect an editorial edit.
        if sum(c.count("\n") for c in comments[0]) != sum(c.count("\n") for c in comments[1]):
            return False
        left, right = map(Counter, comments)
        changed = list((left - right).elements()) + list((right - left).elements())
        if not changed:
            return False
        for text in changed:
            words = re.findall(r"[A-Za-z]+", text)
            if not words or any(w.casefold() not in safe_words for w in words) or re.search(r"[^A-Za-z\s/*.,:;-]", text):
                return False
    return True


def cmd_record(a):
    run = load_run(a.run_dir)
    pr = planned(run, a.number)
    owned(run, pr)
    if a.outcome == "failed":
        release(run, pr, *(["--defer", "+2w"] if pr.get("action") == "ping" else []))
        return 0
    report, comment = outcome_files(run, pr, a.outcome)
    evidence = {} if a.outcome == "ping" else audit_evidence(run, pr)
    blockers = [f for f in evidence.get("findings", []) if f.get("severity") in ("medium", "high")]
    if a.outcome in ("commit", "comment", "request-changes") and any(f.get("severity") == "high" for f in blockers):
        raise Usage("high-severity findings require escalate")
    if a.outcome == "comment" and not blockers and not complete_coverage(evidence):
        raise Usage("incomplete coverage; audit remains pending")
    if a.outcome in ("clean", "commit"):
        if not complete_coverage(evidence):
            raise Usage("incomplete coverage; audit remains pending")
        if a.outcome == "commit":
            fix = git(run["checkout"], "rev-parse", fix_branch(pr["number"])).strip()
            path = Path(run["run_dir"]) / ("pr-%d-fix-review.json" % pr["number"])
            check = json.loads(path.read_text())
            scopes = {"tests", "release-notes", "documentation", "comments", "style"}
            if (check.get("head") != fix or check.get("base") != pr["head"]
                    or not check.get("scope") or not set(check["scope"]) <= scopes
                    or check.get("blocking_findings") != []
                    or any(f.get("title") not in check.get("resolved_findings", []) for f in blockers)):
                raise Usage("the exact fix needs an independent review resolving every blocker within the small-fix scope")
        elif blockers:
            raise Usage("blocking findings remain; approval is withheld")
    if a.outcome == "request-changes" and not blockers:
        raise Usage("request-changes requires a confirmed blocking defect")
    if a.outcome == "escalate":
        values = dict(pr_head=pr["head"], pr_base=pr["base_branch"], pr_outcome="escalated",
                      pr_handled_at=now(), pr_handled_by=run["actor"])
        blocking = any(f.get("severity") in ("medium", "high") for f in evidence.get("findings", []))
        if blocking:
            if not comment.is_file():
                raise Usage("a confirmed blocking escalation needs its review draft")
            values.update(pr_draft_head=pr["head"], pr_draft_base=pr["base_branch"], pr_draft_run=run["run_dir"], pr_draft_at=now(),
                          pr_draft_outcome="request-changes", pr_review_body=comment.read_text())
        metadata_update(run, pr, values, "--add-label", run["owner_label"], "--append-notes",
                        report.read_text() + ("\nProposed review:\n" + comment.read_text() if blocking else ""))
        release(run, pr)
        return 0
    if a.outcome == "clean" and not eligible(run, pr):
        values = dict(pr_head=pr["head"], pr_base=pr["base_branch"], pr_outcome="clean",
                      pr_handled_at=now(), pr_handled_by=run["actor"])
    else:
        values = dict(pr_draft_head=pr["head"], pr_draft_base=pr["base_branch"], pr_draft_run=run["run_dir"], pr_draft_at=now(),
                      pr_draft_outcome=a.outcome)
        if a.outcome == "commit":
            values["pr_fix_head"] = fix
        if a.outcome == "clean" and not comment.is_file():
            raise Usage("an eligible approval needs its review body")
        if comment.is_file():
            values["pr_review_body"] = comment.read_text()
        metadata_update(run, pr, values, "--append-notes",
                        "Head %s; outcome %s\n%s" % (pr["head"], a.outcome,
                        comment.read_text() if comment.is_file() else report.read_text()))
        release(run, pr)
        return 0
    metadata_update(run, pr, values, "--append-notes", report.read_text())
    release(run, pr)
    return 0


def q(arg):
    return shlex.quote(str(arg))


def fork_remote(checkout, fork):
    """The remote whose URL names the fork, or a new one named after its owner."""
    owner, repo = fork.split("/")
    urls = {}
    for line in git(checkout, "remote", "-v").splitlines():
        name, url, kind = line.split()[:3]
        if kind != "(push)":
            continue
        parts = re.split(r"[:/]", re.sub(r"\.git$", "", url.rstrip("/")))
        if "/".join(parts[-2:]).lower() == fork.lower():
            return name, None
        urls.setdefault(name, url)
    name = owner.lower()
    if name in urls:
        raise Usage("remote %s points at %s, not at %s" % (name, urls[name], fork))
    return name, "git -C %s remote add %s %s" % (q(checkout), q(name), q("git@github.com:%s.git" % fork))


def live_head(run, pr):
    return json.loads(sh(["gh", "pr", "view", str(pr["number"]), "--repo", run["repo"],
                          "--json", "headRefOid"]))["headRefOid"]


def cmd_handback(a):
    run = load_run(a.run_dir)
    pr = planned(run, a.number)
    outcome_files(run, pr, a.outcome)
    live = live_head(run, pr)
    allowed = {pr["head"]}
    if a.outcome == "commit":
        allowed.add(git(run["checkout"], "rev-parse", fix_branch(pr["number"])).strip())
    if live not in allowed:
        raise Moved("pull request moved since the audit")
    if a.outcome == "request-changes":
        a.post = "request-changes"
    if a.outcome == "clean":
        if not eligible(run, pr):
            raise Usage("clean pull request needs the maintainer's look")
    if a.outcome in ("failed", "escalate"):
        raise Usage("this outcome has no handback")
    # apply rechecks the bead and remote before each action, including a resumed push.
    script = Path(__file__).resolve()
    args = ["python3", str(script), "apply", ".", str(a.number), a.outcome, "--post", a.post]
    if a.outcome == "commit" and live == pr["head"]:
        name, add = fork_remote(run["checkout"], pr["fork"])
        if add:
            print(add + " &&")
    print("cd %s &&" % q(Path(a.run_dir).resolve()))
    print(" ".join(q(x) for x in args) + ";")
    return 0


def posted(run, pr, body, review, since, approved_head=None):
    login = json.loads(sh(["gh", "api", "user"]))["login"]
    endpoint = "pulls/%d/reviews" if review else "issues/%d/comments"
    pages = json.loads(sh(["gh", "api", "--paginate", "--slurp", "repos/%s/" % run["repo"] + endpoint % pr["number"]]))
    return any(row.get("body") == body and row.get("user", {}).get("login") == login
               and (row.get("submitted_at") or row.get("created_at", "")) >= since
               and (approved_head is None or (row.get("state") == "APPROVED" and row.get("commit_id") == approved_head))
               for page in pages for row in page)


def pending_draft(run, pr, outcome):
    b = bead(run, pr)
    m = b.get("metadata") or {}
    if b.get("assignee"):
        raise Usage("pull request is held by " + b["assignee"])
    if m.get("pr_draft_head") != pr["head"] or m.get("pr_draft_run") != run["run_dir"]:
        raise Usage("draft superseded or already completed")
    if m.get("pr_draft_outcome") != outcome:
        raise Usage("draft outcome changed")
    return m


def cmd_apply(a):
    run = load_run(a.run_dir)
    pr = planned(run, a.number)
    m = pending_draft(run, pr, a.outcome)
    outcome_files(run, pr, a.outcome)
    live = live_head(run, pr)
    target = pr["head"]
    if a.outcome == "commit":
        target = git(run["checkout"], "rev-parse", fix_branch(pr["number"])).strip()
        if target != m.get("pr_fix_head"):
            raise Usage("fix commit changed after its independent review")
        if live not in (pr["head"], target):
            raise Moved("pull request moved since the audit")
        if live != target:
            name, add = fork_remote(run["checkout"], pr["fork"])
            if add:
                raise Usage("add the fork remote from the handback first")
            git(run["checkout"], "push", name, "%s:%s" % (fix_branch(pr["number"]), pr["head_branch"]))
            if live_head(run, pr) != target:
                raise Usage("push succeeded; wait for GitHub to show the fix head, then resume")
    elif live != target:
        raise Moved("pull request moved since the audit")
    if a.outcome == "clean":
        evidence = audit_evidence(run, pr)
        if not complete_coverage(evidence) or not eligible(run, pr):
            raise Usage("approval eligibility changed")
        sh(["gh", "pr", "checks", str(pr["number"]), "--repo", run["repo"], "--watch", "--fail-fast"])
        if live_head(run, pr) != target:
            raise Moved("pull request moved while waiting for CI")
        pending_draft(run, pr, a.outcome)
        _, comment = outcome_files(run, pr, a.outcome)
        body = comment.read_text()
        if body != m.get("pr_review_body"):
            raise Usage("draft body changed; prepare a new draft")
        if not posted(run, pr, body, True, m["pr_draft_at"], approved_head=target):
            sh(["gh", "pr", "review", str(pr["number"]), "--repo", run["repo"], "--approve", "--body-file", str(comment)])
        pending_draft(run, pr, a.outcome)
        sh(["gh", "pr", "merge", str(pr["number"]), "--repo", run["repo"], "--merge", "--match-head-commit", target])
        result = "approved"
    else:
        _, comment = outcome_files(run, pr, a.outcome)
        body = comment.read_text()
        if body != m.get("pr_review_body"):
            raise Usage("draft body changed; prepare a new draft")
        pending_draft(run, pr, a.outcome)
        if live_head(run, pr) != target:
            raise Moved("pull request moved before posting")
        review = a.outcome == "request-changes"
        if not posted(run, pr, body, review, m["pr_draft_at"]):
            cmd = ["gh", "pr", "review" if review else "comment", str(pr["number"]), "--repo", run["repo"]]
            if review:
                cmd.append("--request-changes")
            sh(cmd + ["--body-file", str(comment)])
        result = "fixed" if a.outcome == "commit" else a.outcome
    values = dict(pr_head=target, pr_base=pr["base_branch"], pr_outcome=result,
                  pr_handled_at=now(), pr_handled_by=run["actor"], pr_draft_head=None,
                  pr_draft_run=None, pr_draft_outcome=None, pr_fix_head=None)
    extra = ["--defer", "+2w"] if a.outcome != "clean" else []
    metadata_update(run, pr, values, *extra)
    return 0


def cmd_release_run(a):
    run = load_run(a.run_dir)
    items = json.loads(bd(run, "list", "--label", "pr-review", "--all", "--limit", "0", "--json"))
    for item in items:
        if item.get("assignee") == run["actor"]:
            release(run, {"bead": item["id"]})
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="review-queue", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("start", help="fetch, put the routine worktree at the base, open a run directory")
    s.add_argument("--checkout", required=True, help="the repository's main checkout")
    s.add_argument("--repo", required=True, help="OWNER/NAME on GitHub")
    s.add_argument("--remote", required=True, help="remote that holds the base branch")
    s.add_argument("--branch", required=True, help="base branch")
    s.add_argument("--comment-only", action="append", default=[], metavar="LOGIN",
                   help="author whose pull requests get a comment, never a commit")
    s.add_argument("--date", help="run date, YYYY-MM-DD (default today)")
    s.add_argument("--bead-prefix", default="pr", help="shared per-PR bead prefix")
    s.add_argument("--owner-label", default="needs-owner", help="waiting-for-maintainer label")
    s.set_defaults(fn=cmd_start)

    q = sub.add_parser("queue", help="fetch the review queue to queue.json")
    q.add_argument("run_dir")
    q.add_argument("numbers", nargs="*", type=int, help="restrict the run to these pull requests")
    q.set_defaults(fn=cmd_queue)

    pl = sub.add_parser("plan", help="claim unhandled PR beads; write plan.json")
    pl.add_argument("run_dir")
    pl.set_defaults(fn=cmd_plan)

    pr = sub.add_parser("prompt", help="print the audit worker's whole prompt")
    pr.add_argument("run_dir")
    pr.add_argument("number", type=int)
    pr.set_defaults(fn=cmd_prompt)

    f = sub.add_parser("fix-worktree", help="create or reset the fix worktree at the audited head")
    f.add_argument("run_dir")
    f.add_argument("number", type=int)
    f.set_defaults(fn=cmd_fix_worktree)

    r = sub.add_parser("record", help="record the outcome or stage a pending handback")
    r.add_argument("run_dir")
    r.add_argument("number", type=int)
    r.add_argument("outcome", choices=OUTCOMES)
    r.set_defaults(fn=cmd_record)

    for name, fn in (("handback", cmd_handback), ("apply", cmd_apply)):
        h = sub.add_parser(name, help="draft a resumable command" if name == "handback" else
                           "perform external actions; run only on the maintainer's explicit invocation")
        h.add_argument("run_dir")
        h.add_argument("number", type=int)
        h.add_argument("outcome", choices=OUTCOMES)
        h.add_argument("--post", default="comment", choices=["comment", "request-changes"])
        h.set_defaults(fn=fn)

    cleanup = sub.add_parser("release-run", help="release only claims held by this saved run")
    cleanup.add_argument("run_dir")
    cleanup.set_defaults(fn=cmd_release_run)

    a = p.parse_args(argv)
    try:
        return a.fn(a)
    except Moved as e:
        print("review-queue: %s" % e, file=sys.stderr)
        return 1
    except (Usage, OSError, ValueError, KeyError) as e:
        print("review-queue: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
