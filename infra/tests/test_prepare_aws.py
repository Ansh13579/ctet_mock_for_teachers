from contextlib import closing
import hashlib
import json
import sqlite3

import pytest

from scripts import prepare_aws


def make_library(path, with_chunk=True):
    with closing(sqlite3.connect(path)) as db:
        db.executescript('''
            CREATE TABLE sources (id TEXT PRIMARY KEY, title TEXT, path TEXT,
                subjects TEXT, kind TEXT, url TEXT, pages INTEGER,
                indexed_pages INTEGER, chunks INTEGER, status TEXT, note TEXT);
            CREATE TABLE chunks (id TEXT PRIMARY KEY, source_id TEXT,
                page INTEGER, text TEXT, subjects TEXT);
            CREATE TABLE attempts (id TEXT, questions TEXT, answers TEXT);
            CREATE TABLE jobs (id TEXT, message TEXT);
            INSERT INTO sources VALUES ('book', 'Teaching', 'C:/private/notes.pdf',
                '["cdp"]', 'official_reference', 'https://example.com/source',
                1, 1, 1, 'indexed', '');
            INSERT INTO attempts VALUES ('student-private', 'hidden answer key', 'private selections');
            INSERT INTO jobs VALUES ('secret-job', 'private job history');
        ''')
        if with_chunk:
            db.execute('INSERT INTO chunks VALUES (?,?,?,?,?)',
                       ('book:p1:c0', 'book', 1, 'Inclusive education supports learner participation and accessibility.', '["cdp"]'))
        db.commit()


def test_export_is_read_only_searchable_and_excludes_private_records(tmp_path):
    source = tmp_path / 'source.sqlite3'
    destination = tmp_path / 'export/index.sqlite3'
    make_library(source)
    previous = hashlib.sha256(source.read_bytes()).hexdigest()
    result = prepare_aws.export_index(source, destination)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == previous
    assert result['sources'] == result['chunks'] == 1
    assert result['sha256'] == hashlib.sha256(destination.read_bytes()).hexdigest()
    with closing(sqlite3.connect(destination)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert 'attempts' not in tables
        assert 'jobs' not in tables
        assert 'state_documents' not in tables
        assert db.execute('SELECT path FROM sources').fetchone()[0] == ''
        assert db.execute("SELECT id FROM chunks_fts WHERE chunks_fts MATCH 'accessibility'").fetchone()[0] == 'book:p1:c0'
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    assert b'student-private' not in destination.read_bytes()
    assert b'C:/private/notes.pdf' not in destination.read_bytes()


def test_bad_export_preserves_existing_index(tmp_path):
    source = tmp_path / 'empty.sqlite3'
    destination = tmp_path / 'index.sqlite3'
    make_library(source, with_chunk=False)
    destination.write_bytes(b'previous working index')
    with pytest.raises(ValueError, match='no readable chunks'):
        prepare_aws.export_index(source, destination)
    assert destination.read_bytes() == b'previous working index'


def test_prepare_only_copies_allowlisted_source_files(tmp_path, monkeypatch):
    repo = tmp_path / 'repo'
    repo.mkdir()
    for directory in ('app', 'resources', 'web'):
        (repo / directory).mkdir()
    (repo / 'app/main.py').write_text('app = None\n', encoding='utf-8')
    (repo / 'app/secret.env').write_text('NEVER_PACKAGE_ME', encoding='utf-8')
    (repo / '.env').write_text('NEVER_READ_ME', encoding='utf-8')
    (repo / 'private.pdf').write_bytes(b'PDF')
    (repo / 'requirements.txt').write_text('fastapi>=0.115\npytest>=8\nplaywright>=1\n', encoding='utf-8')
    (repo / 'resources/resource_manifest.json').write_text('[]', encoding='utf-8')
    for name in ('index.html', 'app.js', 'dataset.js', 'i18n.js', 'styles.css'):
        (repo / 'web' / name).write_text('public', encoding='utf-8')
    monkeypatch.setattr(prepare_aws, 'ROOT', repo)
    output = repo / 'build/aws'
    result = prepare_aws.prepare(output, repo / 'unused.sqlite3', skip_index=True)
    names = {p.relative_to(output).as_posix() for p in output.rglob('*') if p.is_file()}
    assert result['index'] is None
    assert '.env' not in names
    assert 'app/secret.env' not in names
    assert 'private.pdf' not in names
    assert 'app/main.py' in names
    assert (output / 'requirements.txt').read_text() == 'fastapi>=0.115\n'
    assert not any('NEVER_' in p.read_text(encoding='utf-8') for p in output.rglob('*') if p.is_file())


def test_prepare_refuses_preexisting_nonbuild_directory(tmp_path):
    output = tmp_path / 'important'
    output.mkdir()
    (output / 'keep.txt').write_text('keep', encoding='utf-8')
    with pytest.raises(ValueError, match='existing CTET build'):
        prepare_aws.prepare(output, tmp_path / 'not-needed.sqlite3', skip_index=True)
    assert (output / 'keep.txt').read_text() == 'keep'


def test_destination_stays_below_workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(prepare_aws, 'ROOT', tmp_path)
    assert prepare_aws.workspace_destination('build/aws') == tmp_path / 'build/aws'
    for invalid in ('.', '..', '../external', 'app', 'data'):
        with pytest.raises(ValueError):
            prepare_aws.workspace_destination(invalid)
