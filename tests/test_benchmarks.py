"""Benchmark correctness and containment; no providers, schedulers or broker calls."""
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from tools.benchmarks.common import (ROOT, GIB, MIB, RunDirectory, clock_flags,
                                    positive_float, alias)
from tools.benchmarks.offline_worker import fixture_payload
from tools.benchmarks.offline_workload import child_environment, summarize
from tools.benchmarks.resource_monitor import ProcessTree, rate, summarize as monitor_summary


@pytest.mark.parametrize('value', ['nan', 'inf', '-inf', '0', '-1'])
def test_invalid_numeric_arguments(value):
    import argparse
    with pytest.raises(argparse.ArgumentTypeError):
        positive_float(value)


def test_alias_rejects_paths():
    with pytest.raises(Exception):
        alias('/Users/private/name')


def test_output_is_exclusive_and_confined(tmp_path):
    with RunDirectory(tmp_path) as run:
        run.write('report.json', {'ok': True})
        with pytest.raises(FileExistsError):
            run.write('report.json', {})
        with pytest.raises(ValueError):
            run.open('../settings.sqlite3')
        assert json.loads((run.path / 'report.json').read_text()) == {'ok': True}
    with RunDirectory(tmp_path) as second:
        assert second.run_id != run.run_id


def test_output_rejects_symlink_root(tmp_path):
    target = tmp_path / 'production'
    target.mkdir()
    (tmp_path / 'benchmark-results').symlink_to(target, target_is_directory=True)
    with pytest.raises((OSError, ValueError)):
        RunDirectory(tmp_path)
    assert list(target.iterdir()) == []


def test_output_rejects_artifact_symlink(tmp_path):
    original = tmp_path / 'settings.sqlite3'
    original.write_bytes(b'unchanged')
    with RunDirectory(tmp_path) as run:
        (run.path / 'report.json').symlink_to(original)
        with pytest.raises(FileExistsError):
            run.write('report.json', {})
    assert original.read_bytes() == b'unchanged'


def test_clocks_and_units():
    assert not clock_flags(1, 1, 1)
    assert 'clock_discontinuity_or_suspend' in clock_flags(90, 1, 1)
    assert 'sampling_gap' in clock_flags(5, 5, 1)
    assert rate(SimpleNamespace(bytes_recv=2*MIB), SimpleNamespace(bytes_recv=0), 'bytes_recv', 2) == 1
    assert rate(None, None, 'bytes_recv', 1) is None
    assert rate(SimpleNamespace(bytes_recv=0), SimpleNamespace(bytes_recv=1), 'bytes_recv', 1) is None


class FakeProcess:
    def __init__(self, pid, created=1):
        self.pid, self.created, self.cpu = pid, created, 0
        self.child_list = []
        self.running = True

    def create_time(self): return self.created
    def is_running(self): return self.running
    def children(self, recursive=True): return self.child_list
    def oneshot(self): return self
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def cpu_times(self): return (self.cpu, 0)
    def memory_info(self): return SimpleNamespace(rss=GIB)
    def num_threads(self): return 1


def test_tree_cpu_cumulative_and_creation_identity():
    root = FakeProcess(100)
    lib = SimpleNamespace(Process=lambda pid: root, Error=RuntimeError, NoSuchProcess=RuntimeError)
    tree = ProcessTree(lib, 100)
    tree.sample(10)
    root.cpu = 3
    result = tree.sample(12)
    assert result['cpu_one_core_pct'] == 150
    assert result['cpu_seconds_observed'] == 3
    assert result['rss_gib'] == 1
    child = FakeProcess(101)
    root.child_list = [child]
    assert 'new_process_partial_cpu' in tree.sample(13)['reasons']
    root.child_list = []
    assert 'process_disappeared_partial_cpu' in tree.sample(14)['reasons']
    root.created = 2
    assert tree.sample(15)['reasons'] == ['target_unavailable_or_reused']


def test_report_does_not_mix_idle_workload_and_unavailable():
    rows = []
    for kind, cpu in [('idle', 0), ('workload', 100), ('unavailable', None)]:
        rows.append(dict(sample_class=kind, cpu_one_core_pct=cpu, cpu_capacity_pct=cpu,
                         rss_gib=None, host_cpu_pct=None, interval_monotonic_s=1,
                         host_available_ram_gib=None, host_net_recv_mib_s=None,
                         host_disk_read_mib_s=None, cpu_seconds_observed=1))
    report = monitor_summary(rows, 90, 3, 'workload', ['sampling_gap'])
    assert not report['valid']
    assert report['coverage_fraction'] == 2/3
    assert report['groups']['workload']['metrics']['cpu_one_core_pct']['median'] == 100


def test_environment_never_inherits_credentials(monkeypatch, tmp_path):
    monkeypatch.setenv('ETORO_API_KEY', 'secret-sentinel')
    monkeypatch.setenv('AUTOT_DATA_DIR', '/production')
    env = child_environment(tmp_path, 1)
    assert 'ETORO_API_KEY' not in env
    assert env['AUTOT_DATA_DIR'] == str(tmp_path / 'data')
    assert 'secret-sentinel' not in json.dumps(env)


def test_fixtures_are_deterministic_and_ordered():
    first = fixture_payload(2, 64)
    assert first == fixture_payload(2, 64)
    assert first[0] == ['SYN0000', 'SYN0001']
    assert first != fixture_payload(3, 64)
    for rows in first[1].values():
        assert all(high >= max(op, close) and low <= min(op, close) and volume > 0
                   for op, high, low, close, volume in rows)


def worker(tmp_path, config):
    return subprocess.run([sys.executable, '-I', '-B', str(ROOT / 'tools/benchmarks/offline_worker.py')],
                          cwd=tmp_path, env=child_environment(tmp_path, 1), input=json.dumps(config),
                          text=True, capture_output=True, timeout=60)


def test_offline_repeats_are_equivalent_and_do_not_create_databases(tmp_path):
    completed = worker(tmp_path, dict(symbols=2, bars=64, workers=2, warmup=1, repeats=2, sample_interval=.1))
    assert completed.returncode == 0, completed.stdout + completed.stderr
    payload = json.loads(completed.stdout)
    report = summarize(payload)
    assert report['valid'], payload
    assert report['valid_runs'] == 2
    assert report['output_equivalent']
    assert report['metrics']['duration_s']['median'] > 0
    assert all(r['successful_symbols'] == 2 and r['failed_symbols'] == 0 for r in payload['runs'])
    assert not list(tmp_path.rglob('*.sqlite3'))
    assert str(ROOT) not in completed.stdout
    assert str(tmp_path) not in completed.stdout


def test_failure_and_inequivalence_are_never_successful():
    def row(valid=True, checksum='a'):
        return dict(valid=valid, warmup=False, invalid_reasons=[], output_checksum=checksum,
                    symbols_per_second=1, duration_s=1, analysis_s=1, fixture_loading_s=0,
                    cpu_seconds=1, peak_sampled_rss_gib=1, processing_worker_s=1, processing_wall_s=1)
    report = summarize({'runs': [row(), row(False, None)]})
    assert not report['valid'] and report['valid_runs'] == 1
    payload = {'runs': [row(), row(checksum='b')]}
    assert summarize(payload)['valid_runs'] == 0
    assert all(r['symbols_per_second'] is None for r in payload['runs'])


@pytest.mark.parametrize('operation', [
    'import socket; socket.socket()',
    'import sqlite3; sqlite3.connect(":memory:")',
    'import autot.broker.paper_broker',
    'import autot.daily_scanner',
    'import autot.market_data.market_data_manager',
    'import dotenv',
    'open(ROOT / ".env").read()',
    'open(ROOT / "data_storage/paper_trading/ledger.sqlite3", "a")',
    'import subprocess; subprocess.run(["echo", "forbidden"])',
])
def test_child_safety_guards_block_side_effects(tmp_path, operation):
    code = f'''
import sys
from pathlib import Path
ROOT = Path({str(ROOT)!r})
sys.path.insert(0, str(ROOT))
from tools.benchmarks.isolation import install
install(Path.cwd(), ROOT)
try:
    exec({operation!r})
except (PermissionError, ImportError):
    print('blocked')
else:
    raise SystemExit('guard failed')
'''
    result = subprocess.run([sys.executable, '-I', '-B', '-c', code], cwd=tmp_path,
                            env=child_environment(tmp_path, 1), text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == 'blocked'
