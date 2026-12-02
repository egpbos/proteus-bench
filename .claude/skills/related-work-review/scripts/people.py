"""People whose code a pull request changes, as JSON on stdout.

CLONE is a clone of OWNER/REPO. For every author it lists the base lines the PR deletes or
rewrites, the changed functions they wrote lines of or first added, their commits to the changed
files in the 12 months before the PR's base commit, their last commit anywhere in the
repository in that window, and the linked items (--items) they opened. Works on open and merged
PRs. When CLONE lacks the base or head commit, it fetches them, the head as refs/related/NUMBER;
delete that ref afterwards.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

MONTHS = 12
HUNK = re.compile(r'^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@')
NOREPLY = re.compile(r'^(?:\d+\+)?([\w-]+)@users\.noreply\.github\.com$')


def git(clone, *args):
    return subprocess.run(
        ['git', '-C', clone, '-c', 'core.quotePath=false', *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def gh(*args):
    cmd = ['gh', *args]
    return subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=60).stdout


def changed_lines(clone, base, head):
    """{(base path, head path): ([base lines deleted or rewritten], [head lines added])}.

    An added file has its head path twice, a deleted file its base path twice."""
    out, old_path = defaultdict(lambda: ([], [])), None
    for line in git(clone, 'diff', '-U0', '--find-renames', base, head).splitlines():
        if line.startswith('--- '):
            old_path = line[6:].rstrip('\t') if line.startswith('--- a/') else None
        elif line.startswith('+++ '):
            new_path = line[6:].rstrip('\t') if line.startswith('+++ b/') else old_path
            paths = (old_path or new_path, new_path)
        elif m := HUNK.match(line):
            old, new = int(m[1]), int(m[3])
            old_n, new_n = (1 if g is None else int(g) for g in (m[2], m[4]))
            out[paths][0].extend(range(old, old + old_n))
            out[paths][1].extend(range(new, new + new_n))
    return out


def functions(source):
    """[(first, last, qualified name, is_class)] of every function and class, with decorators."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    spans = []

    def walk(node, prefix):
        for child in ast.iter_child_nodes(node):
            inner = prefix
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f'{prefix}{child.name}'
                first = min([child.lineno, *(d.lineno for d in child.decorator_list)])
                spans.append((first, child.end_lineno, name, isinstance(child, ast.ClassDef)))
                inner = f'{name}.'
            walk(child, inner)

    walk(tree, '')
    return spans


def enclosing(spans, line):
    inside = [s for s in spans if s[0] <= line <= s[1]]
    return min(inside, key=lambda s: s[1] - s[0]) if inside else None


def has(clone, sha):
    cmd = ['git', '-C', clone, 'cat-file', '-e', f'{sha}^{{commit}}']
    return subprocess.run(cmd, capture_output=True, check=False).returncode == 0


def source(clone, rev, path):
    try:
        return git(clone, 'show', f'{rev}:{path}')
    except subprocess.CalledProcessError:
        return ''


def blame(clone, rev, path, lines):
    """{line: (email, name, sha)} for the given base lines, in one blame call."""
    if not lines:
        return {}
    ranges = []
    for n in sorted(lines):
        if ranges and ranges[-1][1] == n - 1:
            ranges[-1][1] = n
        else:
            ranges.append([n, n])
    ranges = [arg for a, b in ranges for arg in ('-L', f'{a},{b}')]
    text = git(clone, 'blame', '-w', '-M', '-C', '--line-porcelain', *ranges, rev, '--', path)
    out, line_no, name = {}, None, None
    for line in text.splitlines():
        if m := re.match(r'^([0-9a-f]{40}) \d+ (\d+)', line):
            sha, line_no = m[1], int(m[2])
        elif line.startswith('author '):
            name = line[7:]
        elif line.startswith('author-mail '):
            out[line_no] = (line[13:-1].lower(), name, sha)
    return out


def first_added(clone, head, path, name):
    """(email, name, sha, date) of the commit that introduced the qualified name in path,
    followed over renames; None when the commits that add `def name(` do not show one."""
    needle = f'def {name.rsplit(".", 1)[-1]}('
    log = git(
        clone,
        'log',
        head,
        '--follow',
        '--name-status',
        '--format=%x00%H%x09%ae%x09%an%x09%as',
        '-S',
        needle,
        '--',
        path,
    )
    for entry in reversed(log.split('\0')[1:]):
        meta, *changes = filter(None, entry.splitlines())
        sha, email, author, date = meta.split('\t')
        paths = changes[-1].split('\t')
        defines = [
            any(s[2] == name for s in functions(source(clone, rev, at)))
            for rev, at in ((sha, paths[-1]), (f'{sha}^', paths[1]))
        ]
        if defines[0]:
            return None if defines[1] else (email.lower(), author, sha, date)
    return None


def touched(spans, head_spans, old, new):
    """Base spans of the functions that hold a deleted line or, by name, an added line."""
    head_spans = [s for s in head_spans if not s[3]]
    spans = [s for s in spans if not s[3]]
    names = {s[2] for line in new if (s := enclosing(head_spans, line))}
    return {s for s in spans if s[2] in names} | {
        s for line in old if (s := enclosing(spans, line))
    }


def login(repo, email, sha):
    """Lowercase GitHub login of a commit author, from a noreply address or else the commit's
    author. GitHub logins ignore case; a noreply address may not keep it."""
    m = NOREPLY.match(email)
    found = m[1] if m else gh('api', f'repos/{repo}/commits/{sha}', '--jq', '.author.login')
    return found.strip().lower() or None


def record():
    return {
        'login': None,
        'names': set(),
        'emails': set(),
        'sha': None,
        'removed_lines': Counter(),
        'function_lines': Counter(),
        'first_added': set(),
        'recent_commits': set(),
        'last_commit': '',
        'last_repo_commit': '',
        'items': [],
    }


def add(people, email, name, sha):
    p = people[email.lower()]
    p['names'].add(name)
    p['emails'].add(email.lower())
    p['sha'] = p['sha'] or sha
    return p


def window(clone, base):
    """(since, until) ISO dates: the months before the base commit."""
    base_time = int(git(clone, 'log', '-1', '--format=%ct', base))
    since = datetime.fromtimestamp(base_time - MONTHS * 30.44 * 86400, UTC)
    return since.date().isoformat(), datetime.fromtimestamp(base_time, UTC).date().isoformat()


def last_repo_commit(repo, login, since, until):
    """Date of the login's last commit in the repository in the window, from GitHub, so that
    every email of the login counts; '' when there is none."""
    query = (
        f'repos/{repo}/commits?author={login}&since={since}T00:00:00Z&until={until}T23:59:59Z'
    )
    return gh('api', f'{query}&per_page=1', '--jq', '.[0].commit.author.date // ""').strip()[
        :10
    ]


def collect(clone, base, head):
    """{email: record} from blame of the changed lines and functions, and the recent log."""
    since, _ = window(clone, base)
    people = defaultdict(record)

    for (path, head_path), (old, new) in changed_lines(clone, base, head).items():
        spans, head_spans = (
            functions(source(clone, rev, name)) if name.endswith('.py') else []
            for rev, name in ((base, path), (head, head_path))
        )
        for line, (email, name, sha) in blame(clone, base, path, old).items():
            span = enclosing(spans, line)
            key = f'{path}::{span[2] if span else ""}'
            add(people, email, name, sha)['removed_lines'][key] += 1
        changed = touched(spans, head_spans, old, new)
        owners = blame(clone, base, path, {n for s in changed for n in range(s[0], s[1] + 1)})
        for span in changed:
            for line in range(span[0], span[1] + 1):
                email, name, sha = owners[line]
                add(people, email, name, sha)['function_lines'][f'{path}::{span[2]}'] += 1
            if hit := first_added(clone, head, head_path, span[2]):
                email, name, sha, date = hit
                add(people, email, name, sha)['first_added'].add(
                    f'{path}::{span[2]} {sha[:9]} {date}'
                )
        log = git(clone, 'log', base, f'--since={since}', '--format=%ae %H %as %an', '--', path)
        for row in log.splitlines():
            email, sha, date, name = row.split(' ', 3)
            p = add(people, email, name, sha)
            p['recent_commits'].add(sha)
            p['last_commit'] = max(p['last_commit'], date)
    for row in git(clone, 'log', base, f'--since={since}', '--format=%ae%x09%as').splitlines():
        email, date = row.split('\t')
        if (p := people.get(email.lower())) is not None:
            p['last_repo_commit'] = max(p['last_repo_commit'], date)
    return people


def by_login(repo, people, cache):
    """Merge the records of one person: by GitHub login, else by an identical name.

    Found logins are kept in CACHE/logins.json; a failed lookup is tried again next time."""
    path = cache / 'logins.json'
    known = json.loads(path.read_text()) if path.exists() else {}
    out, unresolved = {}, []
    for email, p in people.items():
        p['login'] = known.get(email) or login(repo, email, p['sha'])
        if not p['login']:
            unresolved.append(p)
            continue
        known[email] = p['login']
        merge(out.setdefault(p['login'], {**record(), 'login': p['login']}), p)
    for p in unresolved:
        same = next((q for q in out.values() if q['names'] & p['names']), None)
        merge(same or out.setdefault(min(p['emails']), {**record(), 'login': None}), p)
    path.write_text(json.dumps(known, indent=1, sort_keys=True))
    return out


def merge(into, p):
    for key in ('names', 'emails', 'first_added', 'recent_commits'):
        into[key] |= p[key]
    for key in ('removed_lines', 'function_lines'):
        into[key] += p[key]
    into['last_commit'] = max(into['last_commit'], p['last_commit'])
    into['last_repo_commit'] = max(into['last_repo_commit'], p['last_repo_commit'])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('clone')
    parser.add_argument('repo')
    parser.add_argument('number', type=int)
    parser.add_argument('--items', nargs='*', default=[], help='N or OWNER/REPO#N')
    parser.add_argument('--cache', type=Path, default=Path('related-cache'))
    args = parser.parse_args()
    pr = json.loads(
        gh(
            'pr',
            'view',
            str(args.number),
            '-R',
            args.repo,
            '--json',
            'author,baseRefOid,headRefOid',
        )
    )
    if not all(has(args.clone, sha) for sha in (pr['baseRefOid'], pr['headRefOid'])):
        git(
            args.clone,
            'fetch',
            '-q',
            'origin',
            pr['baseRefOid'],
            f'+refs/pull/{args.number}/head:refs/related/{args.number}',
        )
    head = pr['headRefOid']
    base = git(args.clone, 'merge-base', pr['baseRefOid'], head).strip()
    args.cache.mkdir(parents=True, exist_ok=True)
    people = by_login(args.repo, collect(args.clone, base, head), args.cache)
    for ref in args.items:
        repo, _, n = ref.rpartition('#')
        repo = repo or args.repo
        item = json.loads(gh('issue', 'view', n, '-R', repo, '--json', 'author,title'))
        key = item['author']['login'].lower()
        people.setdefault(key, {**record(), 'login': key})['items'].append(
            f'{repo}#{n} {item["title"]}'
        )
    since, until = window(args.clone, base)
    for key, p in people.items():
        if p['login'] and key == p['login']:
            p['last_repo_commit'] = max(
                p['last_repo_commit'], last_repo_commit(args.repo, key, since, until)
            )
    owner = pr['author']['login'].lower()
    out = []
    for p in people.values():
        p.pop('sha')
        p['recent_commits'] = len(p['recent_commits'])
        bot = re.search(r'\[bot\]|\bbot\b', f'{p["login"]} {" ".join(p["names"])}', re.I)
        p['excluded'] = 'pr_author' if p['login'] == owner else 'bot' if bot else None
        for key in ('names', 'emails', 'first_added'):
            p[key] = sorted(p[key])
        for key in ('removed_lines', 'function_lines'):
            p[key] = dict(sorted(p[key].items(), key=lambda kv: (-kv[1], kv[0])))
        out.append(p)
    out.sort(
        key=lambda p: (-sum(p['removed_lines'].values()), -sum(p['function_lines'].values()))
    )
    json.dump(
        {'pr_author': owner, 'base': base, 'head': head, 'people': out}, sys.stdout, indent=1
    )


if __name__ == '__main__':
    main()
