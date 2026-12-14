import json
import sqlite3
from pathlib import Path

import pytest

from autot import backup
from autot.application.recovery import diagnostics
from autot.broad_market_context.store import BroadMarketStore
from autot.broad_market_context.service import assess as broad_assess
from autot.sector_context.store import SectorStore
from tests.test_backup import stores
from tests.test_sector_context import observation, NOW


def test_optional_evidence_backup_restore_and_health(stores,tmp_path):
    old = backup.create_backup()['path']
    sector = SectorStore().save(observation())
    broad = BroadMarketStore().save(broad_assess({},now=NOW))
    assert backup.verify_backup(old)
    assert len(backup.backup_health()['advisory_databases_not_in_latest_backup'])==2
    assert diagnostics()['databases']['sector_context']['state']=='OK'
    from tests.broker_fixtures import legacy_journal
    legacy_journal()
    path = backup.create_backup()['path']
    manifest = backup.verify_backup(path)
    assert set(manifest['optional_databases']) == set(backup.OPTIONAL_DATABASES)
    assert backup.backup_health()['advisory_databases_not_in_latest_backup']==[]
    restored = tmp_path / 'restored'
    backup.restore_backup(path,restored)
    for relative, expected in [('sector_context/assessments.sqlite3',sector),('broad_market_context/assessments.sqlite3',broad)]:
        with sqlite3.connect(restored/relative) as db:
            assert json.loads(db.execute('SELECT payload FROM assessments').fetchone()[0])==expected
    (Path(path)/'sector_context/assessments.sqlite3').unlink()
    with pytest.raises(backup.BackupError): backup.verify_backup(path)


def test_legacy_backup_and_unused_health(stores):
    path = Path(backup.create_backup()['path'])
    file = path/'manifest.json'
    manifest = json.loads(file.read_text())
    manifest.pop('optional_databases')
    manifest['version'] = 1
    for key in ('inventory', 'broker_recovery', 'operational_consistency'):
        manifest.pop(key)
    manifest['verification'] = 'verified at creation'
    (path / 'manifest.sha256').unlink()
    file.write_text(json.dumps(manifest))
    assert backup.verify_backup(path)
    health = diagnostics()
    assert health['databases']['sector_context']['state']=='NOT_CREATED'
    assert health['databases']['broad_market_context']['state']=='NOT_CREATED'


def test_corrupt_optional_source_fails_backup(stores):
    path = SectorStore().path
    path.write_bytes(b'broken')
    with pytest.raises(sqlite3.DatabaseError): backup.create_backup()
