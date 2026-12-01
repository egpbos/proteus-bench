"""Tests for the related-work skill's related.py, with GitHub replaced by stubs.

Contract clauses: diff_terms credits a changed line to the innermost definition from the hunk
header or an earlier def, not to a method shown in the header, under both paths of a renamed
file, with file headers read only before a file's first hunk; a statement at the indent of a
def or less ends it on its own side of the diff while a comment or a closing bracket does
not; config fields count as terms and test functions do not; pr_files uses the GraphQL file list unless the PR renames a file or changes more files than
it holds, lists the earlier path of a renamed file, and records a list that stays short;
subject_terms gives the names of a PR's definitions without the path; pr_diff records a refused diff
with its first stderr line, else the exit status; refs reads qualified, URL and bare
references; mentions needs word boundaries; each why_related reason fires only on its own
evidence; repo_items keeps open items and PRs merged in the window, and stops paging merged
PRs once a page ends before the window.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from subprocess import CalledProcessError
from types import SimpleNamespace

import pytest

pytestmark = [pytest.mark.unit, pytest.mark.timeout(30)]

SOLVER = 'src/pkg/solver.py'


@pytest.fixture(autouse=True)
def _no_diffs(related, monkeypatch):
    monkeypatch.setattr(related, 'pr_diff', lambda *_: [])


def _terms(related, monkeypatch, diff):
    monkeypatch.setattr(related, 'pr_diff', lambda *_: diff.splitlines())
    return related.diff_terms('o/r', 1, 'sha', None)


def test_diff_terms_credits_hunk_header_and_defs(related, monkeypatch):
    """A change under a hunk header def, and one after a def line, go to those functions."""
    diff = f"""diff --git a/{SOLVER} b/{SOLVER}
--- a/{SOLVER}
+++ b/{SOLVER}
@@ -10,3 +10,3 @@ def solve(x):
     y = x + 1
-    return y
+    return 2 * y
@@ -40,3 +40,4 @@ class Model:
     def step(self):
+        self.n += 1
         return self.n
"""
    assert _terms(related, monkeypatch, diff) == {f'{SOLVER}::solve', f'{SOLVER}::step'}


def test_diff_terms_top_level_statement_ends_function(related, monkeypatch):
    """A module-level change after a function is not credited to that function."""
    diff = f"""diff --git a/{SOLVER} b/{SOLVER}
--- a/{SOLVER}
+++ b/{SOLVER}
@@ -20,4 +20,4 @@ def solve(x):
     return y


 LIMIT = 3
-TOL = 1e-6
+TOL = 1e-8
"""
    assert _terms(related, monkeypatch, diff) == set()


def test_diff_terms_class_attribute_after_method(related, monkeypatch):
    """A class attribute after a method belongs to the class, not to the method."""
    diff = f"""diff --git a/{SOLVER} b/{SOLVER}
--- a/{SOLVER}
+++ b/{SOLVER}
@@ -1,4 +1,4 @@
 class Model:
     def solve(self):
         return 1
-    timeout = 1
+    timeout = 2
"""
    assert _terms(related, monkeypatch, diff) == {f'{SOLVER}::Model'}


def test_diff_terms_sides_keep_own_definitions(related, monkeypatch):
    """A deleted class attribute does not end the method that an added line extends."""
    diff = f"""diff --git a/{SOLVER} b/{SOLVER}
--- a/{SOLVER}
+++ b/{SOLVER}
@@ -1,4 +1,5 @@
 class Model:
     def solve(self):
         self.compute()
-    timeout = 1
+        self.ready = True
+    timeout = 2
"""
    assert _terms(related, monkeypatch, diff) == {f'{SOLVER}::Model', f'{SOLVER}::solve'}


def test_diff_terms_method_after_header_method(related, monkeypatch):
    """GitHub shows a method in the hunk header without its indent; the next method in the
    hunk is its own term, not one nested in the header method."""
    diff = f"""diff --git a/{SOLVER} b/{SOLVER}
--- a/{SOLVER}
+++ b/{SOLVER}
@@ -10,6 +10,6 @@ def start(self):
         x = 1
-        return x
+        return 2 * x

     def stop(self):
-        return 1
+        return 2
"""
    assert _terms(related, monkeypatch, diff) == {f'{SOLVER}::start', f'{SOLVER}::stop'}


def test_diff_terms_renamed_file_under_both_paths(related, monkeypatch):
    """A change in a renamed file is a term of the old and the new path; the next file's
    terms do not carry the old path on."""
    diff = """diff --git a/src/old.py b/src/new.py
--- a/src/old.py
+++ b/src/new.py
@@ -1,2 +1,2 @@ def f():
-    return 1
+    return 2
diff --git a/src/added.py b/src/added.py
--- /dev/null
+++ b/src/added.py
@@ -0,0 +1,2 @@
+def g():
+    return 1
"""
    assert _terms(related, monkeypatch, diff) == {
        'src/old.py::f',
        'src/new.py::f',
        'src/added.py::g',
    }


def test_diff_terms_removed_dash_line_keeps_paths(related, monkeypatch):
    """Changed content lines that read as file headers in the diff neither drop nor add a
    path, so the change after them counts under the file's own path only."""
    diff = f"""diff --git a/{SOLVER} b/{SOLVER}
--- a/{SOLVER}
+++ b/{SOLVER}
@@ -1,6 +1,5 @@
 NOTE = \"\"\"
--- a/obsolete.py
+++ b/current.py
 \"\"\"
 def solve(x):
-    return x
+    return 2 * x
"""
    assert _terms(related, monkeypatch, diff) == {f'{SOLVER}::solve'}


def test_diff_terms_signature_close_keeps_function(related, monkeypatch):
    """The closing line of a multi-line signature does not end the function."""
    diff = f"""diff --git a/{SOLVER} b/{SOLVER}
--- a/{SOLVER}
+++ b/{SOLVER}
@@ -1,5 +1,5 @@
 def solve(
     x,
 ):
-    return x
+    return 2 * x
"""
    assert _terms(related, monkeypatch, diff) == {f'{SOLVER}::solve'}


def test_diff_terms_column_zero_comment_keeps_function(related, monkeypatch):
    """A comment at column 0 inside a function does not end it."""
    diff = f"""diff --git a/{SOLVER} b/{SOLVER}
--- a/{SOLVER}
+++ b/{SOLVER}
@@ -20,3 +20,4 @@ def solve(x):
     y = x
 # disabled: y = 0
+    y += 1
"""
    assert _terms(related, monkeypatch, diff) == {f'{SOLVER}::solve'}


def test_diff_terms_config_fields_and_tests(related, monkeypatch):
    """A changed config field is a term; a changed test function is not."""
    diff = """diff --git a/src/proteus/config/_struct.py b/src/proteus/config/_struct.py
--- a/src/proteus/config/_struct.py
+++ b/src/proteus/config/_struct.py
@@ -5,2 +5,2 @@ class Struct:
-    tol: float = 1e-6
+    tol: float = 1e-8
diff --git a/tests/test_solver.py b/tests/test_solver.py
--- a/tests/test_solver.py
+++ b/tests/test_solver.py
@@ -1,2 +1,2 @@ def test_solve():
-    assert solve(1) == 2
+    assert solve(1) == 4
"""
    assert _terms(related, monkeypatch, diff) == {'src/proteus/config/_struct.py::tol'}


def _pr(paths, changed_files, change='MODIFIED'):
    return {
        'number': 9,
        'changedFiles': changed_files,
        'files': {'nodes': [{'path': p, 'changeType': change} for p in paths]},
    }


def test_pr_files_uses_graphql_list_when_complete(related, monkeypatch):
    """A PR whose file list is complete needs no REST call."""
    monkeypatch.setattr(related, 'gh', pytest.fail)
    assert related.pr_files('o/r', _pr(['a.py', 'b.py'], 2)) == ['a.py', 'b.py']


def test_pr_files_pages_past_graphql_limit(related, monkeypatch):
    """A PR with more changed files than listed is read from the paginated REST API."""
    calls = []
    pages = [[{'filename': 'a.py'}], [{'filename': 'z z.py'}]]
    monkeypatch.setattr(related, 'gh', lambda *a: calls.append(a) or json.dumps(pages))
    assert related.pr_files('o/r', _pr(['a.py'], 2)) == ['a.py', 'z z.py']
    assert calls[0][:3] == ('api', '--paginate', '--slurp')
    assert 'repos/o/r/pulls/9/files' in calls[0][3]
    assert related.NOT_READ == {}


def test_pr_files_lists_earlier_path_of_rename(related, monkeypatch):
    """A renamed file sends the PR to the REST API, which gives the earlier path too."""
    listed = [{'filename': 'new.py', 'previous_filename': 'old.py'}, {'filename': 'b.py'}]
    monkeypatch.setattr(related, 'gh', lambda *a: json.dumps([listed]))
    assert related.pr_files('o/r', _pr(['new.py', 'b.py'], 2, 'RENAMED')) == [
        'new.py',
        'old.py',
        'b.py',
    ]
    assert related.NOT_READ == {}


def test_pr_diff_records_refused_diff(related, monkeypatch, tmp_path):
    """A refused diff is recorded with the first stderr line, or the exit status without one."""
    monkeypatch.undo()

    def refuse(stderr):
        def gh(*_):
            raise CalledProcessError(1, 'gh', stderr=stderr)

        return gh

    monkeypatch.setattr(related, 'gh', refuse('diff too large\nsee docs\n'))
    assert related.pr_diff('o/r', 3, 'sha', tmp_path) == []
    monkeypatch.setattr(related, 'gh', refuse(''))
    assert related.pr_diff('o/r', 4, 'sha', tmp_path) == []
    assert related.NOT_READ == {
        'o/r#3': 'diff: diff too large',
        'o/r#4': 'diff: gh exit status 1',
    }


def test_pr_files_records_short_rest_list(related, monkeypatch):
    """A REST list shorter than the changed-file count is recorded, not passed off as whole."""
    listed = [{'filename': 'a.py'}, {'filename': 'b.py'}]
    monkeypatch.setattr(related, 'gh', lambda *a: json.dumps([listed]))
    assert related.pr_files('o/r', _pr(['a.py'], 3500)) == ['a.py', 'b.py']
    assert related.NOT_READ == {'o/r#9': 'files: 2 of 3500 listed'}


def test_subject_terms_names_of_pr_definitions(related, monkeypatch):
    """A PR subject's names are its changed definitions without the path, so that a
    candidate that names the function alone matches."""
    subj = {
        **_pr([SOLVER], 1),
        '__typename': 'PullRequest',
        'title': 'Speed up',
        'body': None,
        'headRefName': 'speed',
        'headRefOid': 'sha',
        'commits': {'nodes': []},
        'closingIssuesReferences': {'nodes': []},
    }
    monkeypatch.setattr(related, 'graphql', lambda *a, **k: {'issueOrPullRequest': subj})
    monkeypatch.setattr(related, 'diff_terms', lambda *_: {f'{SOLVER}::run_step'})
    assert related.subject_terms('o/r', 9, None)[3] == {'run_step'}


def test_refs_reads_qualified_url_and_bare(related):
    """Qualified, URL and bare references resolve; a word before # is not a reference."""
    text = 'see o/r#3, #4 and https://github.com/x/y/pull/5, not foo#6'
    assert related.refs(text, 's/t') == {('o/r', 3), ('s/t', 4), ('x/y', 5)}


def test_mentions_needs_word_boundaries(related):
    """A term inside a longer name is not a mention."""
    assert related.mentions('call run_x here', {'run_x'}) == ['run_x']
    assert related.mentions('call run_xy and xrun_x', {'run_x'}) == []


ARGS = SimpleNamespace(repo='o/r', number=5, cache=None)


def _item(repo='o/r', body='', paths=('src/pkg/solver.py',)):
    return {
        **_pr(paths, len(paths)),
        'repo': repo,
        'kind': 'PR',
        'number': 7,
        'title': 'Tune things',
        'body': body,
        'headRefOid': 'sha7',
    }


def _why(related, item, **subject):
    parts = (set(subject.get(k, ())) for k in ('files', 'defs', 'terms', 'linked'))
    return related.why_related(item, ARGS, tuple(parts))


def test_why_linked_from_subject_needs_same_repo(related):
    """A linked item counts only with its own repository."""
    assert _why(related, _item(), linked={('o/r', 7)}) == {'linked_from_subject': True}
    assert _why(related, _item(), linked={('x/y', 7)}) == {}


def test_why_links_to_subject_resolves_bare_refs_in_own_repo(related):
    """A bare #5 in another repository's item names that repository's #5, not the subject."""
    assert _why(related, _item(repo='x/y', body='Follows o/r#5')) == {'links_to_subject': True}
    assert _why(related, _item(repo='x/y', body='Follows #5')) == {}


def test_why_same_files_matches_path_suffix(related):
    """A subject path matches a candidate path that ends with it after a slash."""
    assert _why(related, _item(), files={'pkg/solver.py'}) == {'same_files': [SOLVER]}
    assert _why(related, _item(paths=('src/pkg/xsolver.py',)), files={'pkg/solver.py'}) == {}


def test_why_same_definitions_intersects_diff_terms(related, monkeypatch):
    """Only definitions both PRs change are reported."""
    theirs = {f'{SOLVER}::solve', f'{SOLVER}::other'}
    monkeypatch.setattr(related, 'diff_terms', lambda *_: theirs)
    why = _why(related, _item(), files={SOLVER}, defs={f'{SOLVER}::solve', f'{SOLVER}::x'})
    assert why == {'same_files': [SOLVER], 'same_definitions': [f'{SOLVER}::solve']}


def test_why_changes_lines_naming_ignores_context(related, monkeypatch):
    """Without subject definitions, a term on a changed line counts and on a context line not."""
    diff = ['+    dispatch_script(x)', ' other(y)']
    monkeypatch.setattr(related, 'pr_diff', lambda *_: diff)
    why = _why(related, _item(), terms={'dispatch_script', 'other'})
    assert why == {'changes_lines_naming': ['dispatch_script']}


def test_why_mentions_skips_paths_in_other_repos(related):
    """Another repository's item matches identifiers in its text, not paths."""
    item = _item(repo='x/y', body=f'uses {SOLVER} and run_x')
    assert _why(related, item, terms={SOLVER, 'run_x'}) == {'mentions': ['run_x']}
    assert _why(related, _item(body=f'uses {SOLVER}'), terms={SOLVER}) == {'mentions': [SOLVER]}


def _page(nodes, cursor=None):
    return {
        'pageInfo': {'hasNextPage': cursor is not None, 'endCursor': cursor},
        'nodes': nodes,
    }


def test_repo_items_merged_window_and_paging(related, monkeypatch, tmp_path):
    """Open PRs over two pages and issues are kept; merged PRs only inside the window, and
    the merged listing stops at the first page that ends before the window."""
    now = datetime.now(UTC)

    def iso(days):
        return (now - timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')

    recent = {'number': 1, 'updatedAt': iso(1), 'mergedAt': iso(1)}
    old = {'number': 2, 'updatedAt': iso(20), 'mergedAt': iso(20)}
    merged_cursors = []

    def graphql(query, owner, name, cursor=None):
        if 'issues(' in query:
            return {'issues': _page([{'number': 30}])}
        if 'states:OPEN' in query:
            nodes = [{'number': 10}] if cursor is None else [{'number': 11}]
            return {'pullRequests': _page(nodes, None if cursor else 'open2')}
        merged_cursors.append(cursor)
        nodes = [recent, old] if cursor is None else [{'number': 3, 'updatedAt': iso(30)}]
        return {'pullRequests': _page(nodes, 'merged2')}

    monkeypatch.setattr(related, 'graphql', graphql)
    items = related.repo_items('o/r', tmp_path, 14)
    assert [(i['kind'], i['number']) for i in items] == [
        ('PR', 10),
        ('PR', 11),
        ('PR', 1),
        ('issue', 30),
    ]
    assert merged_cursors == [None]


def test_repo_items_without_merged_window(related, monkeypatch, tmp_path):
    """--merged-days 0 lists no merged PRs at all."""

    def graphql(query, owner, name, cursor=None):
        assert 'MERGED' not in query
        kind = 'issues' if 'issues(' in query else 'pullRequests'
        return {kind: _page([])}

    monkeypatch.setattr(related, 'graphql', graphql)
    assert related.repo_items('o/r', tmp_path, 0) == []
