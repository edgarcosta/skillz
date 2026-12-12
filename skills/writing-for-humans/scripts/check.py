#!/usr/bin/env python3
"""Report prose style, Markdown sentence layout, and preservation findings without rewriting.

Use --new for a new Markdown file or a message draft, or read a draft from stdin.
For an existing Markdown edit, supply --baseline with an exact pre-edit snapshot,
including any changes already present at task start. Capture it in excluded
worktree scratch before the first edit. Never silently substitute HEAD; use a
revision only after verifying byte equality with that pre-edit file.

Layout uses markdown-it-py paragraph maps, including list continuation and
blockquote prose, excluding headings, tables, and fenced or indented code.
Inline code is protected. Hard breaks and multiline code conflicts need review.
With a baseline, only touched paragraphs receive layout checks; preservation
findings separately report whitespace-only reflow, other unchanged-word byte
edits, deletion, blank-line changes, and uncertain matching. Style checks still cover the full document.
Review content and intent separately. Sentence candidates are heuristic,
including abbreviation errors.

Use --word-list PATH for a Markdown bullet list of words or phrases to review in
prose, and --pr-template PATH for a PR body length warning against its template.
The length warning fires above twice the larger of the template's nonblank line
count and three lines per section (at least one section).

The final line is clean, findings, or incomplete. Findings exit 0 and require
correction or a specific recorded review disposition before validation is complete.
Incomplete checks exit 2 (unreadable inputs, missing baseline or parser, or an
operational failure). The optional grammar pass is skipped when Harper is absent.
"""
import argparse, bisect, difflib, os, re, shutil, subprocess, sys, tempfile, unicodedata
from pathlib import Path
from itertools import accumulate
# house rule: no hedging qualifiers in prose (check: hedge)
HEDGE = ["perhaps", "a bit", "fairly", "somewhat", "quite", "rather", "arguably", "seemingly", "potentially", "might possibly", "could possibly", "sort of", "kind of", "more or less", "to some extent", "in some sense"]
# house rule: no throat-clearing filler words (check: filler)
FILLER = ["basically", "essentially", "actually", "really", "very", "just", "simply", "in order to", "it is worth noting", "it's worth noting", "worth noting", "note that", "it should be noted", "importantly", "notably", "overall", "additionally", "furthermore", "moreover", "in summary", "in conclusion", "as mentioned", "as you can see", "needless to say", "of course", "obviously", "clearly"]
# house rule: no corporate-speak idioms (check: idiom)
IDIOM = ["circle back", "low-hanging fruit", "on the same page", "moving forward", "going forward", "at the end of the day", "touch base", "deep dive", "boil the ocean", "move the needle", "get the ball rolling", "hit the ground running", "think outside the box", "take a step back", "double-edged sword", "the elephant in the room", "silver bullet", "no-brainer"]
# house rule: no words that read as LLM-generated boilerplate (check: llm-tell)
LLM_TELL = ["delve", "leverage", "robust", "seamlessly", "seamless", "comprehensive", "streamline", "crucial", "pivotal", "landscape", "tapestry", "testament", "underscore", "it's important to note", "it is important to note", "in today's", "ever-evolving", "game-changer", "navigate the", "unlock"]
CATEGORIES = [("hedge", HEDGE), ("filler", FILLER), ("idiom", IDIOM), ("llm-tell", LLM_TELL)]
PREAMBLE = ["this pr", "this pull request", "this change", "this commit", "this patch", "this issue", "i wanted to", "just a", "opening this", "in this pr", "here is", "here's", "sure", "great question", "thank", "welcome"]
CLOSER = ["let me know", "hope this helps", "feel free", "happy to", "thank", "don't hesitate", "any questions"]
TRAILERS = ["Generated with", "Co-Authored-By", "Claude-Session", "claude.ai/code/session"]
FENCE_RE, INLINE_CODE_RE = re.compile(r"^\s*```"), re.compile(r"`[^`\n]+`")
SENT_END_RE = re.compile(r"[.!?](?=\s|$)|:(?=\n|$)|\n(?=\s*(?:[|#>]|[-*+] |\d+\. |\n|$))")
ABBR_ENDINGS = ("e.g.", "i.e.", "vs.")
def mask_lines(lines):
    out, in_fence = [], False
    for line in lines:
        if FENCE_RE.match(line):
            in_fence = not in_fence
            out.append(" " * len(line))
        elif in_fence or line.lstrip().startswith("|"):  # table rows are data, not prose
            out.append(" " * len(line))
        else:
            out.append(INLINE_CODE_RE.sub(lambda m: " " * len(m.group(0)), line))
    return out

# masked whole-doc text + each line's start offset; shared by sentence/keyword checks
def masked_text(lines):
    masked = mask_lines(lines)
    text = "\n".join(masked)
    return text, [0] + list(accumulate(len(l) + 1 for l in masked))

# house rule: ASCII only, no em-dashes/curly quotes/smart punctuation (check: non-ascii)
def check_non_ascii(lines):
    found = []
    for ln, line in enumerate(lines, 1):
        for col, ch in enumerate(line, 1):
            if ch == "\t" or 0x20 <= ord(ch) <= 0x7E or unicodedata.category(ch).startswith("L"):
                continue
            esc = ch.encode("unicode_escape").decode("ascii")
            found.append((ln, "non-ascii", "U+%04X '%s' at column %d" % (ord(ch), esc, col)))
    return found

# house rule: no agent attribution trailer of any kind (check: trailer)
def check_trailer(lines):
    return [(ln, "trailer", "contains '%s'" % t) for ln, line in enumerate(lines, 1)
            for t in TRAILERS if t in line]

# house rule: keep sentences short enough to read in one breath (check: long-sentence)
def check_long_sentence(lines, max_words):
    text, starts = masked_text(lines)
    def flag(found, s, e):
        words = text[s:e].split()
        if len(words) > max_words:
            ln = bisect.bisect_right(starts, s)
            found.append((ln, "long-sentence", "%d words: %s" % (len(words), " ".join(words[:8]))))
    found, start = [], 0
    for m in SENT_END_RE.finditer(text):
        p = m.start()
        if text[:p + 1].lower().endswith(ABBR_ENDINGS):
            continue
        flag(found, start, p + 1)
        start = p + 1
    if text[start:].strip():  # final sentence may lack terminal punctuation, even at EOF
        flag(found, start, len(text))
    return found

# house rule: no throat-clearing, thanks, or welcome before the point (check: preamble)
def check_preamble(lines):
    for i, line in enumerate(lines):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        low = s.lower()
        hit = next((p for p in PREAMBLE if low.startswith(p)), None)
        return [(i + 1, "preamble", "starts with '%s'" % hit)] if hit else []
    return []

# house rule: no sign-off or thanks tacked onto the end (check: closer)
def check_closer(lines):
    for i in range(len(lines) - 1, -1, -1):
        s = lines[i].strip()
        if not s:
            continue
        low = s.lower()
        hit = next((c for c in CLOSER if c in low), None)
        return [(i + 1, "closer", "contains '%s'" % hit)] if hit else []
    return []

def check_keywords(lines, words=()):
    text, starts = masked_text(lines)
    # \s+ between words matches a line-wrapped or multi-spaced phrase too
    patterns = [(kind, re.compile(r"\b(?:%s)\b" % "|".join(
                r"\s+".join(re.escape(p) for p in w.split())
                for w in sorted(words, key=len, reverse=True)), re.IGNORECASE))
                for kind, words in CATEGORIES + ([("jargon", words)] if words else [])]
    found, claimed = [], []
    for kind, pat in patterns:
        for m in pat.finditer(text):
            a, b = m.span()
            if any(x < b and a < y for x, y in claimed):
                continue
            claimed.append((a, b))
            ln = bisect.bisect_right(starts, a)
            found.append((ln, kind, m.group(0)))
    return found

def check_pr_length(lines, template):
    count = lambda rows: sum(bool(line.strip()) for line in rows)
    template_lines = re.sub(r'<!--.*?-->', '', template, flags=re.DOTALL).splitlines()
    sections = sum(bool(re.match(r'^#{1,6}\s', line)) for line in template_lines)
    budget = max(count(template_lines), 3 * max(1, sections))
    length = count(lines)
    if length > 2 * budget:
        return [(1, 'pr-length', '%d nonblank lines; template budget %d; review what the reader needs' % (length, budget))]
    return []


# house rule: run Harper's grammar pass when the binary is available (check: harper)
def run_harper(path, ignore, dialect):
    cmd = (["harper-cli", "lint", "--no-color", "--quiet", "--format", "compact", "--ignore", ignore]
           + (["--dialect", dialect] if dialect else []) + [path])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True)
    except OSError as e:
        raise RuntimeError("harper-cli failed to run: %s" % e) from e
    if proc.returncode not in (0, 1) or (proc.returncode and not proc.stdout.strip()):
        raise RuntimeError("harper-cli failed (exit %d): %s" % (proc.returncode, proc.stderr.strip()))
    # a title may open with an identifier or a Conventional Commits type, so line 1 skips the capitalization rule
    found = [(int(m.group(1)), "harper", m.group(2)) for line in proc.stdout.splitlines()
             for m in [re.match(r"^[^:]*:(\d+):\d+:\s*(.*)$", line)] if m
             and not (m.group(1) == "1" and "SentenceCapitalization" in m.group(2))]
    return list(dict.fromkeys(found))
def process(label, text, real_path, max_words, harper_ok, ignore, dialect, words=(), template=None):
    lines = text.splitlines()
    findings = (check_non_ascii(lines) + check_trailer(lines) + check_long_sentence(lines, max_words)
                + check_preamble(lines) + check_closer(lines) + check_keywords(lines, words))
    if template is not None:
        findings += check_pr_length(lines, template)
    if harper_ok:
        path = real_path
        if path is None:
            fd, path = tempfile.mkstemp(suffix=".md")
            with os.fdopen(fd, "w") as f:
                f.write(text)
        try:
            findings += run_harper(path, ignore, dialect)
        finally:
            if real_path is None:
                os.unlink(path)
    return [(label, ln, kind, detail) for ln, kind, detail in findings]
# Sentence boundaries are candidates for review; abbreviations and fragments remain ambiguous.
ABBREVIATIONS = {'e.g.', 'i.e.', 'vs.', 'etc.', 'mr.', 'mrs.', 'ms.', 'dr.',
                 'prof.', 'fig.', 'no.', 'st.', 'sr.', 'jr.', 'al.', 'cf.',
                 'resp.', 'thm.', 'prop.', 'lem.', 'cor.', 'def.', 'eq.',
                 'sec.', 'ch.', 'ref.'}
TERMINAL = re.compile(r'''[.!?]+["')\]}]*(?=\s|$)''')
CODE = re.compile(r'(?<!`)(`+)(?!`)([\s\S]*?)(?<!`)\1(?!`)')
URL = re.compile(r'https?://[^\s<>]+')


def prose_text(content):
    protected = set()

    def code(match):
        first = content[:match.start()].count('\n')
        protected.update(range(first, first + match.group().count('\n')))
        return re.sub(r'[^\n]', 'X', match.group())

    text = CODE.sub(code, content)
    text = re.sub(r'\]\([^\n]*?\)', ']', text)
    text = re.sub(r'<[^\n>]+>', lambda m: 'X' * len(m.group()), text)

    def url(match):
        original = match.group()
        body = original.rstrip('.,!?;:)]}')
        return 'X' * len(body) + original[len(body):]

    return re.sub(r'[*_~]', '', URL.sub(url, text)), protected


def sentence_ends(text):
    for match in TERMINAL.finditer(text):
        stem = text[:match.start() + 1]
        word = re.search(r'[A-Za-z.]+$', stem)
        word = word.group().lower() if word else ''
        if word in ABBREVIATIONS or re.fullmatch(r'(?:[a-z]\.)+', word):
            continue
        yield match


def paragraph_maps(parser, text):
    source = text.splitlines(keepends=True)
    tokens = parser.parse(text)
    return [(token, ''.join(source[token.map[0]:token.map[1]]))
            for index, token in enumerate(tokens)
            if token.type == 'inline' and index and tokens[index - 1].type == 'paragraph_open']


def paragraph_scope(old, new):
    keys = lambda rows: [' '.join(token.content.split()) for token, _ in rows]
    a, b = keys(old), keys(new)
    checked, findings = set(), []
    for tag, i, j, k, l in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == 'equal':
            for oi, ni in zip(range(i, j), range(k, l)):
                if old[oi][1] != new[ni][1]:
                    kind = 'whitespace-only-reflow' if ' '.join(old[oi][1].split()) == ' '.join(new[ni][1].split()) else 'untouched-paragraph-bytes'
                    findings.append((new[ni][0].map[0] + 1, 'preservation/' + kind,
                                     'paragraph words are unchanged but source bytes differ; review preservation'))
        elif tag == 'insert':
            checked.update(range(k, l))
        elif tag == 'delete':
            for oi in range(i, j):
                findings.append((1, 'preservation/deleted-paragraph',
                                 'baseline paragraph at line %d is absent; review deletion' % (old[oi][0].map[0] + 1)))
            if any(a.count(key) > 1 for key in a[i:j]):
                findings.append((1, 'preservation/uncertain-paragraph-match',
                                 'repeated baseline paragraphs prevent certain matching; review which paragraph changed'))
        else:
            checked.update(range(k, l))
            if j - i != l - k or any(a.count(key) > 1 or b.count(key) > 1 for key in a[i:j] + b[k:l]):
                findings.append((new[k][0].map[0] + 1, 'preservation/uncertain-paragraph-match',
                                 'paragraph split, merge, or repeated text prevents certain matching; review the baseline'))
                if j - i > l - k:
                    findings.append((new[k][0].map[0] + 1, 'preservation/deleted-paragraph',
                                     'fewer revised paragraphs; review possible deletion or merge'))
            elif any(difflib.SequenceMatcher(None, a[oi], b[ni], autojunk=False).ratio() < 0.5
                     for oi, ni in zip(range(i, j), range(k, l))):
                findings.append((new[k][0].map[0] + 1, 'preservation/uncertain-paragraph-match',
                                 'paragraph replacement has little shared text; review matching and possible deletion'))
    return checked, findings


def blank_runs(text):
    blocks, gaps, content, gap = [], [], [], []
    gap_start = 1
    source = text.splitlines(keepends=True)
    for number, line in enumerate(source, 1):
        if not line.strip():
            if content:
                blocks.append(' '.join(''.join(content).split()))
                content = []
                gap_start = number
            gap.append(line)
        else:
            if not content:
                gaps.append((''.join(gap), gap_start))
                gap = []
            content.append(line)
    if content:
        blocks.append(' '.join(''.join(content).split()))
        gap_start = len(source) + 1
    gaps.append((''.join(gap), gap_start))
    return blocks, gaps


def check_blank_lines(before, after):
    a, agaps = blank_runs(before)
    b, bgaps = blank_runs(after)
    pairs = [(0, 0), (len(agaps) - 1, len(bgaps) - 1)]
    for tag, i, j, k, l in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag in ('equal', 'replace') and j - i == l - k:
            pairs.extend((oi, ni) for oi, ni in zip(range(i, j), range(k, l)) if oi and ni)
    # New paragraphs need new separators; compare original gaps at matched blocks.
    changed = {bgaps[ni][1] for oi, ni in pairs if agaps[oi][0] != bgaps[ni][0]}
    return [(line, 'preservation/blank-line-preservation',
             'blank-line bytes differ from the baseline at this separator; review preservation')
            for line in sorted(changed)]


def check_layout(text, before=None):
    try:
        from markdown_it import MarkdownIt
    except ImportError as exc:
        raise ImportError('layout validation did not run: markdown-it-py is unavailable') from exc
    parser = MarkdownIt('commonmark').enable('table')
    paragraphs = paragraph_maps(parser, text)
    checked = set(range(len(paragraphs)))
    findings = []
    if before is not None:
        checked, findings = paragraph_scope(paragraph_maps(parser, before), paragraphs)
        findings += check_blank_lines(before, text)
    for index in sorted(checked):
        token, _ = paragraphs[index]
        cleaned, protected = prose_text(token.content)
        lines, raw = cleaned.split('\n'), token.content.split('\n')
        for offset, line in enumerate(lines):
            number = token.map[0] + offset + 1
            ends = list(sentence_ends(line))
            for match in ends:
                if line[match.end():].strip():
                    findings.append((number, 'same-line-sentence-boundary', 'candidate sentence boundary shares a source line; review and split sentences'))
            if offset + 1 == len(lines):
                continue
            word = re.search(r'[A-Za-z.]+$', line.rstrip())
            if offset in protected:
                findings.append((number, 'multiline-code-span', 'source newline inside inline code conflicts with sentence layout; review syntax before editing'))
            elif raw[offset].endswith('  ') or raw[offset].endswith('\\'):
                findings.append((number, 'explicit-hard-break', 'explicit Markdown hard break in prose; review sentence layout and intended rendering'))
            elif word and word.group().lower() in ABBREVIATIONS:
                findings.append((number, 'ambiguous-sentence-boundary', 'line ends in an abbreviation; review whether the sentence ends or continues'))
            elif (line.strip() and lines[offset + 1].strip()
                  and (not ends or ends[-1].end() != len(line.rstrip()))):
                findings.append((number, 'possible-hard-wrap', 'candidate mid-sentence source newline before line %d; review and join the sentence' % (number + 1)))
    return findings


def read_document(path):
    return Path(path).read_bytes().decode('utf-8')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*", default=["-"])
    ap.add_argument("--max-words", type=int, default=25)
    ap.add_argument("--spelling", action="store_true")
    ap.add_argument('--word-list', help='Markdown bullet list of words or phrases to review in prose.')
    ap.add_argument('--pr-template', help='PR template to compare with the body for a length warning.')
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--new', action='store_true', help='Check a new file or message draft in full.')
    mode.add_argument('--baseline', help='Exact pre-edit snapshot; requires one revised input.')
    args = ap.parse_args()
    args.files = args.files or ['-']
    if args.baseline and len(args.files) != 1:
        print('baseline comparisons require exactly one input', file=sys.stderr)
        print('incomplete')
        return 2
    try:
        words = re.findall(r'^\s*[-*+]\s+(.+?)\s*$', read_document(args.word_list), re.MULTILINE) if args.word_list else ()
        template = read_document(args.pr_template) if args.pr_template else None
    except (OSError, UnicodeError) as exc:
        print('incomplete: %s' % exc, file=sys.stderr)
        print('incomplete')
        return 2
    harper_ok = shutil.which("harper-cli") is not None
    if not harper_ok:
        print("harper-cli not found; grammar pass skipped", file=sys.stderr)
    noise = "UseTitleCase,ExpandAlgorithm,ExpandAlloc,ExpandArgument,ExpandBecause,ExpandConfiguration,ExpandControl,ExpandCoordinate,ExpandDecl,ExpandDependencies,ExpandDereference,ExpandDirectory,ExpandForward,ExpandGovt,ExpandMemoryShorthands,ExpandMinimum,ExpandNotification,ExpandParameter,ExpandPeople,ExpandPerformance,ExpandPointer,ExpandPreference,ExpandPrevious,ExpandStandardInputAndOutput,ExpandThough,ExpandThrough,ExpandTimeShorthands,ExpandVulnerability,ExpandWith,ExpandWithout,SplitWords,DisjointPrefixes,Dashes"  # abbreviation expanders fire on config/repo/env; the rest fire on math compounds and forbidden en dashes
    ignore = noise if args.spelling else "SpellCheck," + noise
    dialect = os.environ.get("HARPER_DIALECT", "")
    all_findings, incomplete = [], False
    for path in args.files:
        real_path = None if path == '-' else path
        label = '<stdin>' if path == '-' else path
        try:
            text = sys.stdin.read() if path == '-' else read_document(path)
            all_findings += process(label, text, real_path, args.max_words, harper_ok, ignore, dialect, words, template)
            if path != '-' and not (args.new or args.baseline):
                raise ValueError('layout validation did not run: supply --baseline for an edit or --new for a new file or draft')
            before = read_document(args.baseline) if args.baseline else None
            findings = check_layout(text, before)
            all_findings += [(label, ln, kind, detail) for ln, kind, detail in findings]
        except (OSError, UnicodeError, ValueError, ImportError, RuntimeError) as exc:
            print('%s: incomplete: %s' % (label, exc), file=sys.stderr)
            incomplete = True
    all_findings.sort(key=lambda t: (t[0], t[1]))
    for label, ln, kind, detail in all_findings:
        print('%s:%d: %s: %s' % (label, ln, kind, detail))
    print('incomplete' if incomplete else 'findings' if all_findings else 'clean')
    return 2 if incomplete else 0
if __name__ == "__main__":
    sys.exit(main())
