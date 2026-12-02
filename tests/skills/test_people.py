"""Tests for the related-work skill's people.py parts that need neither git nor GitHub.

Contract clauses: functions lists every function and class with qualified names and
decorator lines, also inside module-level blocks, and nothing for unparsable source;
enclosing picks the innermost span; touched gives the base functions that hold a deleted
line or share a name with a function holding an added line, never classes; login reads
noreply addresses without GitHub and gives lowercase logins; by_login merges one person's emails by login, else by
name, adds up their blamed lines, keeps their first_added functions, counts a commit once
and caches found logins.
"""

from __future__ import annotations

import json

import pytest

pytestmark = [pytest.mark.unit, pytest.mark.timeout(30)]

SOURCE = """\
import os

if os.name == 'posix':
    def posix_only():
        return 1


class Model:
    @property
    def size(self):
        def inner():
            return 2
        return inner()
"""


def test_functions_qualified_names_and_blocks(people):
    """Definitions inside an if block are found; decorators start the span."""
    assert people.functions(SOURCE) == [
        (4, 5, 'posix_only', False),
        (8, 13, 'Model', True),
        (9, 13, 'Model.size', False),
        (11, 12, 'Model.size.inner', False),
    ]


def test_functions_unparsable_source(people):
    """Source that does not parse has no spans."""
    assert people.functions('def broken(:\n') == []


def test_enclosing_innermost(people):
    """The smallest span that holds the line wins; a line outside all spans has none."""
    spans = people.functions(SOURCE)
    assert people.enclosing(spans, 12)[2] == 'Model.size.inner'
    assert people.enclosing(spans, 10)[2] == 'Model.size'
    assert people.enclosing(spans, 1) is None


def test_touched_by_deleted_line_and_added_name(people):
    """A deleted line marks its base function; an added line marks the base function of the
    same name, wherever it moved; classes are never marked."""
    base = [(1, 3, 'f', False), (5, 9, 'g', False), (10, 20, 'C', True)]
    head = [(1, 3, 'f', False), (8, 14, 'g', False), (15, 30, 'C', True)]
    assert people.touched(base, head, old=[2], new=[]) == {(1, 3, 'f', False)}
    assert people.touched(base, head, old=[], new=[9]) == {(5, 9, 'g', False)}
    assert people.touched(base, head, old=[12], new=[25]) == set()


def test_login_from_noreply_without_github(people, monkeypatch):
    """A noreply address gives the login; other addresses ask GitHub for the commit author;
    a login in capitals comes back lowercase, as a lowercased noreply address gives it."""
    monkeypatch.setattr(people, 'gh', lambda *a: 'Carol\n')
    assert people.login('o/r', '123+Alice@users.noreply.github.com', 'sha') == 'alice'
    assert people.login('o/r', 'bob@users.noreply.github.com', 'sha') == 'bob'
    assert people.login('o/r', 'c@example.org', 'sha') == 'carol'


def _person(people, email, name, shas, lines=None):
    p = people.record()
    p.update(names={name}, emails={email}, sha=shas[0], recent_commits=set(shas))
    for key, n in (lines or {}).items():
        p['removed_lines'][key] = n
        p['function_lines'][key] = 2 * n
        p['first_added'].add(f'{key} {shas[0]}')
    return p


def test_by_login_merges_emails_and_names(people, monkeypatch, tmp_path):
    """Two emails of one login merge, counting a shared commit once and adding up blamed
    lines; an unresolved email joins the person with the same name; another unresolved email
    stays apart."""
    logins = {'a1': 'alice', 'a2': 'alice'}
    monkeypatch.setattr(people, 'gh', lambda *a: logins.get(a[1].rsplit('/', 1)[-1], ''))
    found = {
        'a@work.org': _person(people, 'a@work.org', 'Alice A', ['a1', 's'], {'m.py::f': 3}),
        'a@home.org': _person(people, 'a@home.org', 'Alice A', ['a2', 's'], {'m.py::f': 4}),
        'a@old.org': _person(people, 'a@old.org', 'Alice A', ['x1']),
        'z@else.org': _person(people, 'z@else.org', 'Zed', ['z1']),
    }
    out = people.by_login('o/r', found, tmp_path)
    assert sorted(out) == ['alice', 'z@else.org']
    assert out['alice']['emails'] == {'a@work.org', 'a@home.org', 'a@old.org'}
    assert len(out['alice']['recent_commits']) == 4
    assert out['alice']['removed_lines'] == {'m.py::f': 7}
    assert out['alice']['function_lines'] == {'m.py::f': 14}
    assert out['alice']['first_added'] == {'m.py::f a1', 'm.py::f a2'}
    assert out['z@else.org']['login'] is None
    assert json.loads((tmp_path / 'logins.json').read_text()) == {
        'a@home.org': 'alice',
        'a@work.org': 'alice',
    }


def test_by_login_uses_cache(people, monkeypatch, tmp_path):
    """A cached login needs no GitHub call."""
    (tmp_path / 'logins.json').write_text('{"a@work.org": "alice"}')
    monkeypatch.setattr(people, 'gh', pytest.fail)
    out = people.by_login(
        'o/r', {'a@work.org': _person(people, 'a@work.org', 'A', ['1'])}, tmp_path
    )
    assert list(out) == ['alice']
