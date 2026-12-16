"""Time split of finished PROTEUS runs from their log files alone, without the runner.

A case is one PROTEUS run: the ``proteus_NN.log`` files of its output folder (one per
process start, so a resumed run has several), or another log file with PROTEUS's
header or timing lines, such as a grid's ``logs/<case>.log`` copy of the terminal
output. When both exist for a case, the folder's own logs are read.

Each process start (the header's ``Current time`` line) begins a segment. Its spans
are the ``[INIT_TIMING]`` steps (phase ``init``), the components of its first
``[IT_TIMING]`` line (``first``, where the compilation of a module's first call
lands) and those of the later lines (``loop``). Its clock runs from ``Current time``
to ``Simulation stopped at``; for the last segment of a file without that line (a
killed run) it runs to the file's modification time. ``unlogged`` is the clock
minus the spans: the shutdown, and an iteration that was still running when the run
was killed. The clock starts a little after init's timer and counts whole seconds, so
in a short segment the spans can exceed it; ``unlogged`` is then 0. Log times are the
run host's local time; the modification time is read in this machine's local time zone.
"""

from __future__ import annotations

import os
import re
import statistics
from datetime import datetime
from pathlib import Path

from proteus_bench.collect import last_complete_row
from proteus_bench.logtiming import MARKS, parse

HEADER = re.compile(r'Current time\s+(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)')
STOP = re.compile(r'Simulation stopped at: (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)')
OWN_LOG = re.compile(r'proteus_\d\d\.log')
UNLOGGED = 'unlogged'


def find_cases(paths: list[Path]) -> dict[str, list[Path]]:
    """Case name -> its log files in order, from log files and folders searched for ``*.log``.

    A log reached twice is read once. Another log than ``proteus_NN.log`` is a copy, used
    only when no folder of that case name holds its own logs and only when it holds a
    PROTEUS header or timing line, so other modules' logs are left out. A copy is named
    by its stem, and copies that share a stem, such as a ``stdout.log`` in every run
    folder, by their folders. Raises ValueError when two folders, or two copies, give
    one case name.
    """
    found = [
        Path(os.path.abspath(f))
        for p in paths
        for f in (p.rglob('*.log') if p.is_dir() else [p])
    ]
    # one entry per file, under its real path when it was also reached through a symlink
    unique = {}
    for file in sorted(found, key=lambda f: (f != f.resolve(), f)):
        unique.setdefault(file.resolve(), file)
    files = sorted(unique.values())
    own: dict[Path, list[Path]] = {}
    for file in files:
        if OWN_LOG.fullmatch(file.name):
            own.setdefault(file.parent, []).append(file)
    cases: dict[str, list[Path]] = {}
    for folder, logs in own.items():
        _add(cases, folder.name, logs)
    copies: dict[str, list[Path]] = {}
    for file in files:
        if file.parent not in own and file.stem not in cases and _holds_proteus_lines(file):
            copies.setdefault(file.stem, []).append(file)
    for stem, logs in copies.items():
        for log in logs:
            _add(cases, stem if len(logs) == 1 else log.parent.name, [log])
    return dict(sorted(cases.items()))


def _holds_proteus_lines(log: Path) -> bool:
    with log.open(errors='replace') as lines:
        return any(HEADER.search(line) or any(m in line for m in MARKS) for line in lines)


def _add(cases: dict[str, list[Path]], name: str, logs: list[Path]) -> None:
    if name in cases:
        raise ValueError(
            f'case {name!r} found twice, in {cases[name][0]} and {logs[0]}; '
            'pass the grids one at a time'
        )
    cases[name] = logs


def read_segments(logs: list[Path]) -> list[dict]:
    """Segments in log order: ``start`` and ``end`` (datetime or None), whether a stop line
    gave the end (``stopped``), and the ``parsed`` timing lines.
    """
    segments = [segment for log in logs for segment in _file_segments(log)]
    return [s | {'parsed': parse(s.pop('lines'))} for s in segments]


def _file_segments(log: Path) -> list[dict]:
    segments = []
    with log.open(errors='replace') as lines:
        for line in lines:
            if match := HEADER.search(line):
                segments.append(_segment(_time(match[1])))
            elif any(mark in line for mark in MARKS):
                if not segments:
                    segments.append(_segment(None))
                segments[-1]['lines'].append((0.0, line))  # a log file has no arrival times
            elif segments and (match := STOP.search(line)):
                segments[-1]['end'], segments[-1]['stopped'] = _time(match[1]), True
    if segments and segments[-1]['end'] is None:
        segments[-1]['end'] = datetime.fromtimestamp(log.stat().st_mtime).replace(microsecond=0)
    return segments


def _segment(start: datetime | None) -> dict:
    return {'start': start, 'end': None, 'stopped': False, 'lines': []}


def _time(text: str) -> datetime:
    return datetime.strptime(text, '%Y-%m-%d %H:%M:%S')


def split(segments: list[dict]) -> tuple[dict, dict, list[str]]:
    """Spans ``(phase, module) -> [seconds, calls, longest call]``, the counts and the notes.

    Counts are ``segments``, ``iters`` and ``unlogged_s`` (None when a segment has no
    clock). A note says where the split is incomplete or the clock ends at a file time.
    """
    spans: dict[tuple[str, str], list] = {}
    notes, unlogged, iters = [], 0.0, 0
    for i, segment in enumerate(segments, 1):
        logged = _add_spans(spans, segment['parsed'])
        iters += len(segment['parsed']['iters'])
        notes += _notes(i, segment)
        rest = _clock_rest(segment, logged)
        unlogged = None if unlogged is None or rest is None else unlogged + rest
    if not iters:
        notes.append('no [IT_TIMING] line; was PROTEUS_TIMING=1 set?')
    counts = {'segments': len(segments), 'iters': iters, 'unlogged_s': unlogged}
    return spans, counts, notes


def _add_spans(spans: dict, parsed: dict) -> float:
    """Add a segment's init, first and loop spans to ``spans``; return their seconds."""
    steps = [('init', parsed['init'])] if parsed['init'] else []
    steps += [('first' if n == 0 else 'loop', f) for n, (*_, f) in enumerate(parsed['iters'])]
    logged = 0.0
    for phase, fields in steps:
        for module, seconds in fields.items():
            if module != 'total':
                _count(spans, (phase, module), seconds)
                logged += seconds
    return logged


def _clock_rest(segment: dict, logged: float) -> float | None:
    """The segment's clock minus its spans, floored at 0; None without a clock."""
    if not (segment['start'] and segment['end']):
        return None
    return max(0.0, (segment['end'] - segment['start']).total_seconds() - logged)


def _count(spans: dict, key: tuple[str, str], seconds: float) -> None:
    span = spans.setdefault(key, [0.0, 0, 0.0])
    span[0] += seconds
    span[1] += 1
    span[2] = max(span[2], seconds)


def _notes(i: int, segment: dict) -> list[str]:
    parsed, found = segment['parsed'], []
    if segment['start'] is None:
        found.append(f'segment {i}: no PROTEUS header, so no clock')
    elif segment['end'] is None:
        found.append(f'segment {i}: no stop line before the next segment, so no clock')
    elif not segment['stopped']:
        found.append(f'segment {i}: no stop line; the clock ends at the log file time')
    if parsed['iters'] and parsed['init'] is None:
        found.append(f'segment {i}: no [INIT_TIMING] line, so init is unlogged')
    if parsed['bad']:
        found.append(f'segment {i}: {parsed["bad"]} unreadable timing lines left out')
    return found


def case_folder(logs: list[Path], name: str) -> Path:
    """The folder holding ``proteus_NN.log`` or a copy named after it, else
    ``<grid>/<case>`` for a grid's ``logs/<case>.log``.
    """
    log = logs[0]
    if OWN_LOG.fullmatch(log.name) or log.parent.name == name:
        return log.parent
    return log.parent.parent / log.stem


def status_code(folder: Path) -> int | None:
    """The code on the first line of the folder's ``status`` file, if there is one."""
    path = folder / 'status'
    if not path.is_file():
        return None
    first = path.read_text(errors='replace').split('\n', 1)[0].strip()
    try:
        return int(first)
    except ValueError:
        raise ValueError(
            f'{path}: expected a status code on the first line, found {first!r}'
        ) from None


def simulated_time_yr(folder: Path) -> float | None:
    """``Time`` [yr] in the last complete row of the folder's ``runtime_helpfile.csv``,
    or None without the file or such a row.
    """
    path = folder / 'runtime_helpfile.csv'
    last = last_complete_row(path) if path.is_file() else None
    if last is None:
        return None
    if 'Time' not in last:
        raise ValueError(f'{path}: expected a Time column, found {list(last)[:3]}...')
    return float(last['Time'])


def column(phase: str, module: str) -> str:
    return f'{phase}.{module}'


def case_row(name: str, logs: list[Path]) -> tuple[dict, list[dict]]:
    """The case's row and its span rows.

    The row has the status code, the simulated time reached [yr] and per wall-clock hour
    (only when every segment has a clock), and seconds per ``phase.module`` and ``unlogged``.
    """
    spans, counts, notes = split(read_segments(logs))
    seconds = {column(*key): round(span[0], 3) for key, span in spans.items()}
    unlogged = counts['unlogged_s']
    if unlogged is not None:
        seconds[UNLOGGED] = round(unlogged, 3)
    total_s = round(sum(seconds.values()), 3)
    folder = case_folder(logs, name)
    sim_yr = simulated_time_yr(folder)
    if sim_yr is None:
        notes.append('no complete row in runtime_helpfile.csv, so no simulated time')
    row = {
        'case': name,
        'status': status_code(folder),
        'segments': counts['segments'],
        'iters': counts['iters'],
        'total_s': total_s,
        'sim_time_yr': sim_yr,
        'sim_yr_per_hour': round(sim_yr / total_s * 3600, 3)
        if sim_yr is not None and unlogged is not None and total_s
        else None,
        'notes': '; '.join(notes),
    } | seconds
    span_rows = [
        {
            'case': name,
            'phase': phase,
            'module': module,
            'total_s': round(total, 3),
            'calls': calls,
            'max_s': round(longest, 3),
        }
        for (phase, module), (total, calls, longest) in spans.items()
    ]
    return row, span_rows


def summary(rows: list[dict], columns: list[str]) -> list[dict]:
    """Per column, over cases with iterations: how it follows the spread in ``total_s``.

    ``share``, ``fast_share`` and ``slow_share`` are its share of the summed total over
    all cases, the fastest and the slowest third of the cases; ``corr`` is its Pearson
    correlation with the total; ``spread_share`` is cov(column, total) / var(total).
    Since the columns add up to the total, the shares and the spread shares each add up
    to 1. Statistics that need two cases with different totals are None. Sorted by
    share, largest first.
    """
    cases = sorted((r for r in rows if r['iters']), key=lambda r: r['total_s'])
    third = max(1, len(cases) // 3)
    fast, slow = cases[:third], cases[-third:]
    totals = [r['total_s'] for r in cases]
    spread = len(set(totals)) > 1
    out = []
    for name in columns:
        values = [r.get(name, 0.0) for r in cases]
        out.append(
            {
                'column': name,
                'median_s': round(statistics.median(values), 3) if values else None,
                'share': _share(cases, name),
                'fast_share': _share(fast, name),
                'slow_share': _share(slow, name),
                'corr': _corr(values, totals) if spread else None,
                'spread_share': (
                    round(
                        statistics.covariance(values, totals) / statistics.variance(totals), 4
                    )
                    if spread
                    else None
                ),
            }
        )
    return sorted(out, key=lambda s: -(s['share'] or 0.0))


def _share(cases: list[dict], name: str) -> float | None:
    total = sum(r['total_s'] for r in cases)
    return round(sum(r.get(name, 0.0) for r in cases) / total, 4) if total else None


def _corr(values: list[float], totals: list[float]) -> float | None:
    if len(set(values)) < 2:
        return None
    return round(statistics.correlation(values, totals), 4)
