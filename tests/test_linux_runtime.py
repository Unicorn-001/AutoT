"""Offline portability contracts shared by the Mac and Ubuntu test runs."""
from importlib import metadata
import os
from unittest.mock import Mock

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
import pytest

from autot import backup, runtime, service_manager
from autot.market_data.yfinance_cache import SUPPORTED_CACHE_VERSIONS
from autot.universe.nasdaq_provider import NasdaqTraderProvider


def test_paths_follow_runtime_after_import(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(runtime, 'PROJECT_ROOT', tmp_path / 'checkout')
    for value in ('relative directory', str(tmp_path / 'external')):
        monkeypatch.setenv('AUTOT_DATA_DIR', value)
        monkeypatch.setenv('AUTOT_BACKUP_DIR', value + '-backups')
        expected = runtime.PROJECT_ROOT / value
        assert runtime.initialize_runtime() == expected
        assert NasdaqTraderProvider().cache_dir == expected / 'universe_cache'
        assert backup.backup_directory() == runtime.PROJECT_ROOT / (value + '-backups')
    assert not (runtime.PROJECT_ROOT / 'data_storage').exists()


def inputs(name):
    return [line for raw in (runtime.PROJECT_ROOT / name).read_text().splitlines()
            if (line := raw.partition('#')[0].strip())]


def pins(lines):
    result = {}
    for line in lines:
        req = Requirement(line)
        key = canonicalize_name(req.name)
        assert key not in result
        spec, = req.specifier
        assert spec.operator == '==' and '*' not in spec.version
        result[key] = spec.version
    return result


def test_dependency_layers_and_python_candidate():
    server = pins(inputs('requirements/runtime.in'))
    include, *tools = inputs('requirements/test.in')
    assert include == '-r runtime.in'
    testing = pins(tools)
    assert {'pytest', 'psutil'} <= testing.keys()
    excluded = {'appnope', 'debugpy', 'jupyter', 'notebook', 'ipython', 'alpaca-py', 'python-dotenv'}
    assert not server.keys() & (testing.keys() | excluded)
    assert {'streamlit', 'pandas', 'numpy', 'ta', 'exchange-calendars', 'tzdata',
            'beautifulsoup4', 'certifi', 'requests', 'curl-cffi', 'jinja2', 'packaging',
            'pydantic'} <= server.keys()
    assert (server['yfinance'], server['peewee']) == SUPPORTED_CACHE_VERSIONS
    baseline = pins(inputs('requirements.txt'))
    assert server.items() <= baseline.items()
    for name, version in (server | testing).items():
        dist = metadata.distribution(name)
        assert dist.version == version, name
        # An absent declaration gives no evidence of Linux wheel availability.
        requires = dist.metadata.get('Requires-Python')
        if requires:
            assert '3.12.0' in SpecifierSet(requires), name


def test_process_diagnostics_filter_owner_and_preserve_long_commands(monkeypatch):
    uid = os.getuid()
    command = 'python -m autot.daily_scanner --job fixture'
    ps = Mock(return_value=Mock(stdout=(
        f' {uid} 101 {command}\n{uid + 1} 102 {command}\n'
        f'{uid} 103 /long/{"x" * 200}/{command}\n{uid} 104 ps -ww\n')))
    monkeypatch.setattr(service_manager.subprocess, 'run', ps)
    assert service_manager.process_candidates(owned=(101,)) == [103]
    assert '-ww' in ps.call_args.args[0]
    assert ps.call_args.kwargs['check']


@pytest.mark.parametrize('names,code,expected', [
    ('n127.0.0.1:8501', 0, True),
    ('n*:8501', 0, False),
    ('n127.0.0.1:8501\nn[::]:8501', 0, False),
    ('n127.0.0.1:8501', 1, False),
])
def test_listener_diagnostics(monkeypatch, names, code, expected):
    child = Mock(pid=123)
    child.poll.return_value = None
    run = Mock(return_value=Mock(stdout=f'p123\nf4\n{names}\n', returncode=code))
    monkeypatch.setattr(service_manager.subprocess, 'run', run)
    assert service_manager.owns_listener(child, 8501) is expected
    args = run.call_args.args[0]
    assert args[args.index('-p') + 1] == '123' and '-a' in args
    child.poll.return_value = 0
    assert not service_manager.owns_listener(child, 8501)
    run.assert_called_once()
