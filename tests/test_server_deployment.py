"""Synthetic deployment profiles only. Never operate on the host runtime."""
import pytest

from autot import deployment as dep


@pytest.fixture
def server(tmp_path, monkeypatch):
    root = tmp_path.resolve() / 'runtime'
    backups = tmp_path.resolve() / 'backups'
    root.mkdir()
    backups.mkdir()
    monkeypatch.setenv(dep.REQUIRED, '1')
    monkeypatch.setenv(dep.PROFILE, dep.SERVER)
    monkeypatch.setenv('AUTOT_DATA_DIR', str(root))
    monkeypatch.setenv('AUTOT_BACKUP_DIR', str(backups))
    return dep.Server(root, backups)


def test_local_default_and_explicit(monkeypatch):
    assert dep.local() and dep.configuration() is None
    monkeypatch.setenv(dep.PROFILE, 'local')
    assert dep.local() and dep.configuration() is None


def test_explicit_server(server, monkeypatch):
    assert dep.configuration() == server
    monkeypatch.delenv(dep.REQUIRED)
    assert dep.configuration() == server


@pytest.mark.parametrize('key,value', [
    (dep.PROFILE, None), (dep.PROFILE, ''), (dep.PROFILE, 'local'), (dep.PROFILE, 'server'),
    (dep.REQUIRED, 'false'), ('AUTOT_SERVER_ACTIVE', '1'), ('AUTOT_PAPER_ONLY', '0'),
    ('AUTOT_DATA_DIR', None), ('AUTOT_BACKUP_DIR', ''), ('AUTOT_DATA_DIR', 'relative'),
    ('AUTOT_BACKUP_DIR', '/'), ('AUTOT_DATA_DIR', str(dep.PROJECT_ROOT)),
])
def test_refuse_invalid_profile(server, monkeypatch, key, value):
    if value is None:
        monkeypatch.delenv(key)
    else:
        monkeypatch.setenv(key, value)
    assert not dep.local()
    with pytest.raises(dep.Refused):
        dep.configuration()


def test_alias_and_overlap(server, monkeypatch):
    alias = server.runtime.parent / 'alias'
    alias.symlink_to(server.backups)
    nested = server.runtime / 'nested'
    nested.mkdir()
    for bad in (server.runtime, nested, server.runtime.parent, alias, alias.parent / 'missing'):
        monkeypatch.setenv('AUTOT_BACKUP_DIR', str(bad))
        with pytest.raises(dep.Refused):
            dep.configuration()


@pytest.mark.parametrize('name', ['AUTOT_SERVER_PROFILE', 'AUTOT_DEPLOYMENT_MODE', 'AUTOT_ACTIVATION_FILE'])
def test_partial_server_markers_cannot_select_local(monkeypatch, name):
    monkeypatch.setenv(name, 'server')
    with pytest.raises(dep.Refused):
        dep.configuration()
    with pytest.raises(dep.Refused):
        dep.require_operation()
