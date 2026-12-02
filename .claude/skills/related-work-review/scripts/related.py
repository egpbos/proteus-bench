"""Open issues and pull requests, and pull requests merged in the last --merged-days days, that
relate to one pull request, issue or planned change, as JSON on stdout or, with --brief, one
line per candidate.

NUMBER is a pull request (open or merged) or an issue. Without NUMBER, the subject is a planned
change given only by --terms (paths, functions, config keys). Uses GraphQL and `gh pr diff`, never
the search API, and caches each repository's items for an hour and diffs by head commit.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

ITEM = 'number title body url author{login} updatedAt'
PR_FIELDS = f'{ITEM} isDraft headRefName headRefOid changedFiles files(first:100){{nodes{{path changeType}}}}'
LIST = """query($owner:String!,$name:String!,$cursor:String){repository(owner:$owner,name:$name){
 %s(%s,first:50,after:$cursor){pageInfo{hasNextPage endCursor} nodes{%s}}}}"""
NEWEST_MERGED = 'states:MERGED,orderBy:{field:UPDATED_AT,direction:DESC}'
SUBJECT = """query($owner:String!,$name:String!,$n:Int!){repository(owner:$owner,name:$name){
 issueOrPullRequest(number:$n){__typename ... on Issue{%s}
 ... on PullRequest{%s state mergedAt closingIssuesReferences(first:20){nodes{number}}
 commits(first:100){nodes{commit{message}}}}}}}""" % (ITEM, PR_FIELDS)  # noqa: UP031
DEF = re.compile(r'^\s*(?:async\s+)?(?:def|class)\s+(\w+)')
CONFIG_FIELD = re.compile(r'^[+-]\s*(\w+)\s*:\s*[\w\[]')
REF = re.compile(
    r'(?:github\.com/([\w.-]+/[\w.-]+)/(?:issues|pull)/|([\w.-]+/[\w.-]+)#|(?<![\w/])#)(\d+)'
)
IDENTIFIER = re.compile(r'[a-z][A-Z]|[A-Za-z0-9]_[A-Za-z]|\w\.\w')
PATH = re.compile(r'[\w./-]+\.(?:py|toml|jl|f90|sh|md|ya?ml)\b')
NOT_READ = {}
CACHE_AGE_S = 3600


def gh(*args):
    return subprocess.run(['gh', *args], capture_output=True, text=True, check=True).stdout


def graphql(query, **variables):
    args = ['api', 'graphql', '-f', f'query={query}']
    for k, v in variables.items():
        args += ['-F' if isinstance(v, int) else '-f', f'{k}={v}']
    return json.loads(gh(*args))['data']['repository']


def pages(repo, kind, filters, fields, stop=None):
    owner, name = repo.split('/')
    query, cursor = LIST % (kind, filters, fields), None
    while True:
        extra = {'cursor': cursor} if cursor else {}
        page = graphql(query, owner=owner, name=name, **extra)[kind]
        yield from page['nodes']
        if not page['pageInfo']['hasNextPage'] or (stop and stop(page['nodes'])):
            return
        cursor = page['pageInfo']['endCursor']


def repo_items(repo, cache, merged_days):
    """Open PRs and issues, and PRs merged in the last merged_days days."""
    path = cache / f'{repo.replace("/", "__")}__{merged_days}.json'
    if path.exists() and time.time() - path.stat().st_mtime < CACHE_AGE_S:
        return json.loads(path.read_text())
    since = (datetime.now(UTC) - timedelta(days=merged_days)).strftime('%Y-%m-%dT%H:%M:%SZ')
    prs = list(pages(repo, 'pullRequests', 'states:OPEN', PR_FIELDS))
    if merged_days:
        merged = pages(
            repo,
            'pullRequests',
            NEWEST_MERGED,
            f'{PR_FIELDS} mergedAt',
            lambda nodes: nodes[-1]['updatedAt'] < since,
        )
        prs += [n for n in merged if n['mergedAt'] >= since]
    items = [{**n, 'repo': repo, 'kind': 'PR'} for n in prs] + [
        {**n, 'repo': repo, 'kind': 'issue'} for n in pages(repo, 'issues', 'states:OPEN', ITEM)
    ]
    path.write_text(json.dumps(items))
    return items


def pr_diff(repo, number, sha, cache):
    path = cache / f'{repo.replace("/", "__")}__{number}__{sha}.diff'
    if not path.exists():
        try:
            path.write_text(gh('pr', 'diff', str(number), '-R', repo))
        except subprocess.CalledProcessError as e:
            reason = e.stderr.strip() or f'gh exit status {e.returncode}'
            NOT_READ[f'{repo}#{number}'] = f'diff: {reason.splitlines()[0]}'
            return []
    return path.read_text().splitlines()


def scope(stack, code):
    """Update the stack of (indent, name) of the definitions that hold a line of code.
    Comments and lines that close brackets do not end a definition."""
    text = code.lstrip()
    if not text or text[0] in '#)]}':
        return
    indent = len(code) - len(text)
    while stack and indent <= stack[-1][0]:
        stack.pop()
    if m := DEF.match(code):
        stack.append((indent, m[1]))


def diff_terms(repo, number, sha, cache):
    """{'path::name'} of the innermost definitions holding changed lines, and of changed config
    fields, under the base and the head path of the file. Only definitions seen in the hunk or
    its header count; the base and head sides keep their own definitions. Names are not
    qualified: a GitHub hunk header shows a method without its indent or class."""
    terms, paths, sides, header = set(), set(), ([], []), False
    for line in pr_diff(repo, number, sha, cache):
        if line.startswith('diff --git '):
            paths, header = set(), True
        elif header and line.startswith(('--- a/', '+++ b/')):
            paths.add(line[6:])
        elif line.startswith('@@'):
            sides, header = ([], []), False
            for side in sides:
                scope(side, line.split('@@')[-1][1:])
        elif line and line[0] in ' +-':
            stack = sides[line[0] == '+']
            for side in sides if line[0] == ' ' else [stack]:
                scope(side, line[1:])
            field = any('/config/' in p for p in paths) and CONFIG_FIELD.match(line)
            if line[0] != ' ' and (name := field and field[1] or stack and stack[-1][1]):
                terms |= {f'{p}::{name}' for p in paths}
    return {t for t in terms if not t.split('::')[1].startswith('test_')}


def pr_files(repo, pr):
    """Paths a PR changes, and the earlier path of each renamed file. The GraphQL list holds
    100 files and no earlier paths; past that, or with a rename, the REST API gives them."""
    nodes = pr['files']['nodes']
    if pr['changedFiles'] <= len(nodes) and all(n['changeType'] != 'RENAMED' for n in nodes):
        return [n['path'] for n in nodes]
    url = f'repos/{repo}/pulls/{pr["number"]}/files?per_page=100'
    listed = [f for page in json.loads(gh('api', '--paginate', '--slurp', url)) for f in page]
    if len(listed) < pr['changedFiles']:
        NOT_READ[f'{repo}#{pr["number"]}'] = (
            f'files: {len(listed)} of {pr["changedFiles"]} listed'
        )
    return [
        path for f in listed for path in (f['filename'], f.get('previous_filename')) if path
    ]


def refs(text, repo):
    return {(m[1] or m[2] or repo, int(m[3])) for m in REF.finditer(text or '')}


def mentions(text, terms):
    return sorted(
        t for t in terms if re.search(rf'(?<![\w./]){re.escape(t)}(?!\w)', text or '')
    )


def subject_terms(repo, number, cache):
    if number is None:
        return (
            {'__typename': 'PlannedChange', 'title': '', 'state': 'PLANNED'},
            set(),
            set(),
            set(),
            set(),
        )
    owner, name = repo.split('/')
    subj = graphql(SUBJECT, owner=owner, name=name, n=number)['issueOrPullRequest']
    text = f'{subj["title"]}\n{subj["body"] or ""}'
    if subj['__typename'] == 'Issue':
        files = set(PATH.findall(text))
        names = set(re.findall(r'`([A-Za-z_][\w.]*)(?:\(\))?`', text)) - files
        return subj, files, set(), names, refs(text, repo)
    files = set(pr_files(repo, subj))
    defs = diff_terms(repo, number, subj['headRefOid'], cache)
    text += '\n'.join(
        ['', subj['headRefName'], *(c['commit']['message'] for c in subj['commits']['nodes'])]
    )
    linked = refs(text, repo) | {
        (repo, i['number']) for i in subj['closingIssuesReferences']['nodes']
    }
    linked |= {
        (repo, int(n)) for n in re.findall(r'(?<![\w.])(\d{2,5})(?![\w.])', subj['headRefName'])
    }
    return subj, files, defs, {d.split('::')[1] for d in defs}, linked


def why_related(item, args, subject):
    files, defs, terms, linked = subject
    body = f'{item["title"]}\n{item["body"] or ""}'
    own_repo = item['repo'] == args.repo
    why = {}
    if (item['repo'], item['number']) in linked:
        why['linked_from_subject'] = True
    if (args.repo, args.number) in refs(body, item['repo']):
        why['links_to_subject'] = True
    if own_repo and item['kind'] == 'PR':
        theirs = pr_files(item['repo'], item)
        if shared := sorted(
            f for f in theirs if any(f == p or f.endswith(f'/{p}') for p in files)
        ):
            why['same_files'] = shared
            if defs and (
                same := defs
                & diff_terms(item['repo'], item['number'], item['headRefOid'], args.cache)
            ):
                why['same_definitions'] = sorted(same)
        if not defs:
            diff = pr_diff(item['repo'], item['number'], item['headRefOid'], args.cache)
            changed = '\n'.join(line for line in diff if line[:1] in '+-')
            if hit := mentions(changed, {t for t in terms if '/' not in t}):
                why['changes_lines_naming'] = hit
    if hit := mentions(body, terms if own_repo else {t for t in terms if '/' not in t}):
        why['mentions'] = hit
    return why


def print_brief(candidates):
    for c in candidates:
        state = f'merged {c["merged"][:10]}' if c.get('merged') else 'open'
        why = '; '.join(k if v is True else f'{k} {",".join(v)}' for k, v in c['why'].items())
        print(
            f'{c["repo"]}#{c["number"]} {c["kind"]} {state} @{c["author"]}: {c["title"]} | {why}'
        )
    for item, note in NOT_READ.items():
        print(f'{item}: not read in full ({note})')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('repo')
    parser.add_argument('number', type=int, nargs='?')
    parser.add_argument('--also', nargs='*', default=[])
    parser.add_argument('--terms', nargs='*', default=[])
    parser.add_argument('--cache', type=Path, default=Path('related-cache'))
    parser.add_argument('--merged-days', type=int, default=14)
    parser.add_argument('--brief', action='store_true', help='one line per candidate, not JSON')
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    subj, files, defs, names, linked = subject_terms(args.repo, args.number, args.cache)
    files |= {t for t in args.terms if PATH.fullmatch(t)}
    paths = {p for p in files if not p.endswith('__init__.py')}
    terms = (
        paths
        | {'/'.join(Path(p).parts[-2:]) for p in paths}
        | {n for n in names if IDENTIFIER.search(n.lstrip('_'))}
        | set(args.terms)
    )
    rank = (
        'linked_from_subject',
        'links_to_subject',
        'same_definitions',
        'same_files',
        'changes_lines_naming',
        'mentions',
    )
    out = []
    for repo in [args.repo, *args.also]:
        for item in repo_items(repo, args.cache, args.merged_days):
            if (repo, item['number']) == (args.repo, args.number):
                continue
            if why := why_related(item, args, (files, defs, terms, linked)):
                keep = {
                    k: item[k] for k in ('repo', 'kind', 'number', 'title', 'url', 'updatedAt')
                }
                author = (item['author'] or {}).get('login')
                state = {'merged': item['mergedAt']} if item.get('mergedAt') else {}
                out.append(
                    {
                        **keep,
                        **state,
                        'author': author,
                        'draft': item.get('isDraft'),
                        'why': why,
                    }
                )
    out.sort(key=lambda c: min(rank.index(k) for k in c['why']))
    subject = {
        'repo': args.repo,
        'number': args.number,
        'kind': subj['__typename'],
        'title': subj['title'],
        'state': subj.get('state', 'ISSUE'),
        'files': sorted(files),
        'definitions': sorted(defs),
        'terms': sorted(terms),
        'linked': sorted(f'{r}#{n}' for r, n in linked),
    }
    if args.brief:
        print_brief(out)
    else:
        report = {'subject': subject, 'candidates': out, 'not_read': NOT_READ}
        json.dump(report, sys.stdout, indent=1)


if __name__ == '__main__':
    main()
