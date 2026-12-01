"""Tests for the related-work skill's people.py against small local git repositories.

Contract clauses: changed_lines keys each file by its base and head path, so a renamed file
is read at both, also for names with a space or non-ASCII letters; first_added credits the
commit that introduced the qualified function, not the first function of the same short
name, also over a rename and in a non-ASCII path, and gives None when no commit that adds
`def name(` introduced it; collect finds
a function the PR changes in a renamed file and counts one commit to several changed files
once.
"""

from __future__ import annotations

import os
import subprocess

import pytest

pytestmark = [pytest.mark.smoke, pytest.mark.timeout(60)]

ALICE = ('Alice A', 'alice@example.org')
BOB = ('Bob B', 'bob@example.org')
CAROL = ('Carol C', 'carol@example.org')


def _git(repo, *args, author=ALICE, day=1):
    date = f'2026-01-{day:02d}T12:00:00Z'
    env = {
        **os.environ,
        'GIT_AUTHOR_NAME': author[0],
        'GIT_AUTHOR_EMAIL': author[1],
        'GIT_COMMITTER_NAME': author[0],
        'GIT_COMMITTER_EMAIL': author[1],
        'GIT_AUTHOR_DATE': date,
        'GIT_COMMITTER_DATE': date,
    }
    cmd = ['git', '-C', str(repo), *args]
    return subprocess.run(cmd, check=True, capture_output=True, text=True, env=env).stdout


def _commit(repo, files, author=ALICE, day=1, moves=()):
    for old, new in moves:
        _git(repo, 'mv', old, new)
    for path, text in files.items():
        (repo / path).write_text(text)
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-qm', f'day {day}', author=author, day=day)
    return _git(repo, 'rev-parse', 'HEAD').strip()


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, 'init', '-q')
    return tmp_path


A_RUN = 'class A:\n    def run(self):\n        return 1\n'
B_RUN = '\n\nclass B:\n    def run(self):\n        return 2\n'


def test_first_added_qualified_name(people, repo):
    """B.run is credited to Bob, who added it after Alice added A.run, not to Alice."""
    _commit(repo, {'m.py': A_RUN}, ALICE, 1)
    _commit(repo, {'m.py': A_RUN + B_RUN}, BOB, 2)
    head = _commit(repo, {'m.py': A_RUN + B_RUN.replace('2', '3')}, CAROL, 3)
    email, name, _, date = people.first_added(str(repo), head, 'm.py', 'B.run')
    assert (name, email, date) == ('Bob B', BOB[1], '2026-01-02')
    assert people.first_added(str(repo), head, 'm.py', 'A.run')[1] == 'Alice A'
    assert people.first_added(str(repo), head, 'm.py', 'C.run') is None


def test_first_added_none_after_class_rename(people, repo):
    """B.run made by renaming class A is not credited to Carol, whose later C.run adds the
    next `def run(`; the history does not show who introduced B.run."""
    _commit(repo, {'m.py': A_RUN}, ALICE, 1)
    _commit(repo, {'m.py': A_RUN.replace('class A', 'class B')}, BOB, 2)
    c_run = A_RUN.replace('class A', 'class B') + B_RUN.replace('class B', 'class C')
    head = _commit(repo, {'m.py': c_run}, CAROL, 3)
    assert people.first_added(str(repo), head, 'm.py', 'B.run') is None
    assert people.first_added(str(repo), head, 'm.py', 'C.run')[1] == 'Carol C'


def test_first_added_none_after_class_and_file_rename(people, repo):
    """As after a class rename, also when the commit that adds C.run renames the file."""
    pad = 'x = 1\n' * 20
    _commit(repo, {'old.py': A_RUN + pad}, ALICE, 1)
    b_run = A_RUN.replace('class A', 'class B') + pad
    _commit(repo, {'old.py': b_run}, BOB, 2)
    c_run = b_run + B_RUN.replace('class B', 'class C')
    head = _commit(repo, {'new.py': c_run}, CAROL, 3, moves=[('old.py', 'new.py')])
    assert people.first_added(str(repo), head, 'new.py', 'B.run') is None


def test_first_added_non_ascii_path(people, repo):
    """A function in a file with a non-ASCII name is credited to its author."""
    head = _commit(repo, {'modèle.py': A_RUN}, ALICE, 1)
    assert people.first_added(str(repo), head, 'modèle.py', 'A.run')[1] == 'Alice A'


def test_first_added_over_rename(people, repo):
    """A function first added before its file was renamed is credited to its author."""
    _commit(repo, {'old.py': A_RUN + '\n' + 'x = 1\n' * 20}, ALICE, 1)
    head = _commit(repo, {}, CAROL, 2, moves=[('old.py', 'new.py')])
    assert people.first_added(str(repo), head, 'new.py', 'A.run')[1] == 'Alice A'


def test_changed_lines_keys_rename_and_added_file(people, repo):
    """A renamed and edited file is keyed by both paths, an added file by its path twice, and
    names with a space or a non-ASCII letter are read as they are."""
    body = 'def f():\n' + ''.join(f'    x{i} = {i}\n' for i in range(20))
    base = _commit(repo, {'old.py': body, 'my file.py': 'a = 1\n'}, ALICE, 1)
    edited = body.replace('    x5 = 5\n', '    x5 = 5\n    y = 0\n')
    _git(repo, 'mv', 'old.py', 'new.py')
    head = _commit(repo, {'new.py': edited, 'my file.py': 'a = 2\n', 'é.py': 'z = 1\n'}, BOB, 2)
    assert dict(people.changed_lines(str(repo), base, head)) == {
        ('old.py', 'new.py'): ([], [8]),
        ('my file.py', 'my file.py'): ([1], [1]),
        ('é.py', 'é.py'): ([], [1]),
    }


def test_collect_renamed_file_and_unique_commits(people, repo):
    """An insertion into a function of a renamed file credits that function's author, and
    Bob's one commit to both changed files counts once."""
    body = 'def f():\n' + ''.join(f'    x{i} = {i}\n' for i in range(20))
    _commit(repo, {'old.py': body, 'other.py': 'a = 1\n'}, ALICE, 1)
    base = _commit(repo, {'old.py': body + '\n', 'other.py': 'a = 2\n'}, BOB, 2)
    _git(repo, 'mv', 'old.py', 'new.py')
    edited = body.replace('    x5 = 5\n', '    x5 = 5\n    y = 0\n') + '\n'
    head = _commit(repo, {'new.py': edited, 'other.py': 'a = 3\n'}, CAROL, 3)
    found = people.collect(str(repo), base, head)
    assert found[ALICE[1]]['function_lines'] == {'old.py::f': 21}
    assert len(found[BOB[1]]['recent_commits']) == 1
    assert len(found[ALICE[1]]['recent_commits']) == 1
