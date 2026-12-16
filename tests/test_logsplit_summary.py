"""Tests for proteus_bench.logsplit.summary: how each span follows the cases' totals.

Contract clauses: the summary takes cases with iterations: the share of the summed
time, which orders the columns, the shares in the fastest and slowest third, the
correlation and the spread share cov(column, total) / var(total); both kinds of share
add up to 1 over the columns. Statistics that need two different totals are None.
"""

from __future__ import annotations

import pytest

from proteus_bench import logsplit

pytestmark = [pytest.mark.unit, pytest.mark.timeout(30)]

TOL = 1e-9


def case(total: float, **columns) -> dict:
    return {'case': f'c{total}', 'iters': 1, 'total_s': total} | columns


def test_summary_of_three_cases():
    """Spread shares 67/70 and 3/70 (worked by hand), thirds of one case, correlation 0.327."""
    rows = [case(10.0, a=2.0, b=8.0), case(20.0, a=8.0, b=12.0), case(40.0, a=30.0, b=10.0)]
    rows.append({'case': 'empty', 'iters': 0, 'total_s': 1000.0, 'a': 1000.0})
    by_column = {s['column']: s for s in logsplit.summary(rows, ['b', 'a'])}
    assert list(by_column) == ['a', 'b']
    assert by_column['a']['spread_share'] == pytest.approx(67 / 70, abs=1e-4)
    assert by_column['b']['spread_share'] == pytest.approx(3 / 70, abs=1e-4)
    assert by_column['a']['fast_share'] == pytest.approx(0.2, abs=1e-4)
    assert by_column['a']['slow_share'] == pytest.approx(0.75, abs=1e-4)
    assert by_column['b']['corr'] == pytest.approx(10 / (2 * (700 / 3) ** 0.5), abs=1e-4)
    assert by_column['a']['median_s'] == pytest.approx(8.0, abs=TOL)
    # 40 and 30 of the 70 s summed over the timed cases; with the empty case, 1040 of 1070
    assert by_column['a']['share'] == pytest.approx(40 / 70, abs=1e-4)
    assert by_column['b']['share'] == pytest.approx(30 / 70, abs=1e-4)


def test_summary_thirds_of_six_cases_and_a_missing_column():
    """Six cases give thirds of two; a column a case lacks counts 0 s there."""
    rows = [case(10.0, a=1.0), case(10.0), case(20.0, a=3.0), case(20.0, a=0.0)]
    rows += [case(30.0, a=15.0), case(30.0, a=3.0)]
    (a,) = logsplit.summary(rows, ['a'])
    # Thirds of one case would give 0.1 and 0.1; counting the missing value as 1 s, 0.1
    assert a['fast_share'] == pytest.approx(1 / 20, abs=1e-4)
    assert a['slow_share'] == pytest.approx(18 / 60, abs=1e-4)
    assert a['median_s'] == pytest.approx(2.0, abs=TOL)
    # cov 34 / var 80 by hand; counting the missing value as 1 s would give 0.4
    assert a['spread_share'] == pytest.approx(0.425, abs=1e-4)


def test_summary_without_spread():
    """Equal totals give no correlation and no spread share; a constant column no correlation."""
    rows = [case(10.0, a=2.0, b=8.0), case(10.0, a=4.0, b=6.0)]
    (a,) = logsplit.summary(rows, ['a'])
    assert (a['corr'], a['spread_share']) == (None, None)
    rows = [case(10.0, a=2.0), case(20.0, a=2.0)]
    (a,) = logsplit.summary(rows, ['a'])
    assert a['corr'] is None
    assert a['spread_share'] == pytest.approx(0.0, abs=TOL)


def test_summary_of_capped_cases_orders_by_share():
    """Clock-capped cases end at one total, so no spread share; the share still orders them."""
    rows = [case(10.0, a=2.0, b=8.0), case(10.0, a=4.0, b=6.0)]
    b, a = logsplit.summary(rows, ['a', 'b'])
    assert (b['column'], a['column']) == ('b', 'a')
    assert (b['share'], a['share']) == pytest.approx((0.7, 0.3), abs=1e-4)


def test_summary_of_two_cases_correlates():
    """Two cases with two distinct values of a column correlate fully; the median keeps fractions."""
    (a,) = logsplit.summary([case(10.0, a=0.5), case(20.0, a=1.0)], ['a'])
    assert a['corr'] == pytest.approx(1.0, abs=1e-4)
    assert a['median_s'] == pytest.approx(0.75, abs=TOL)


def test_summary_without_timed_cases():
    """Cases without iterations (timing off) give a row per column with no statistics."""
    rows = [{'case': 'x', 'iters': 0, 'total_s': 30.0, 'unlogged': 30.0}]
    (row,) = logsplit.summary(rows, ['unlogged'])
    assert row.pop('column') == 'unlogged'
    assert row == dict.fromkeys(
        ('median_s', 'share', 'fast_share', 'slow_share', 'corr', 'spread_share')
    )
