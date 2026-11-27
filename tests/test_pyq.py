import hashlib
import json
from pathlib import Path
import sqlite3

from pypdf import PdfWriter
from fastapi.testclient import TestClient
import pytest

from app import config, library, pyq
from app.storage import connection
from scripts import prepare_aws


@pytest.fixture
def dataset(tmp_path, monkeypatch):
    root = tmp_path / 'workspace'
    folder = root / 'resources/09_pyq_dataset'
    (folder / 'files').mkdir(parents=True)
    (root / 'resources/resource_manifest.json').write_text('[]', encoding='utf-8')
    monkeypatch.setattr(pyq, 'DATASET_DIR', folder)
    monkeypatch.setattr(library, 'ROOT', root)
    monkeypatch.setattr(library, 'DATA', tmp_path)
    monkeypatch.setattr(prepare_aws, 'ROOT', root)
    paper = folder / 'files/paper.pdf'
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.write(paper)
    digest = hashlib.sha256(paper.read_bytes()).hexdigest()
    base = {'id': 'ctet-2016-feb-paper-i', 'exam': 'CTET', 'cycle': 'February 2016',
            'exam_date': '2016-02-21', 'paper': 'I', 'kind': 'question_paper',
            'set': 'A', 'language': 'Hindi/English', 'official': True,
            'verification': 'official', 'source_page': 'https://ctet.nic.in/archive/',
            'url': 'https://example.test/paper.pdf', 'path': 'files/paper.pdf',
            'status': 'downloaded', 'sha256': digest, 'pages': 1, 'size_bytes': paper.stat().st_size,
            'matching_keys': ['ctet-2016-feb-key-i', 'invented-key'], 'key_match_status': 'candidate'}
    key = {**base, 'id': 'ctet-2016-feb-key-i', 'kind': 'answer_key', 'matching_keys': []}
    def write(records=None, coverage=None):
        (folder / 'pyq_manifest.json').write_text(json.dumps({'version': 1, 'as_of': '2026-11-22',
             'records': [base, key] if records is None else records, 'coverage': coverage or []}), encoding='utf-8')
    write()
    return root, folder, base, key, write


def test_catalogue_enforces_exam_year_date_and_file_scope(dataset, monkeypatch):
    _, _, base, key, write = dataset
    records = [base, key, {**base, 'id': 'bihar', 'exam': 'BTET'},
               {**base, 'id': 'special', 'exam': 'UPTET', 'cycle': 'UP Special TET 2026'},
               {**base, 'id': 'super', 'exam': 'UPTET', 'cycle': 'SuperTET 2021'},
               {**base, 'id': 'too-old', 'exam_date': '2015-12-01'},
               {**base, 'id': 'future', 'exam_date': '2026-12-13'},
               {**base, 'id': 'malformed-date', 'exam_date': '2026-99-99'},
               {**base, 'id': 'outside-path', 'path': '../paper.pdf'},
               {**base, 'id': 'outside-symlink', 'path': '/tmp/paper.pdf'},
               {**base, 'id': 'windows-path', 'path': 'C:\\private\\paper.pdf'},
               {**base, 'id': 'uptet-cycle2015-held2016', 'exam': 'UPTET', 'cycle': '2015', 'exam_date': '2016-02-02'}]
    write(records)
    result = pyq.pyq_catalogue()
    assert {r['exam'] for r in result['records']} == {'CTET', 'UPTET'}
    assert len(result['records']) == 6
    assert result['counts']['pdfs'] == 3
    assert all('path' not in r for r in result['records'])
    assert all(str(pyq.DATASET_DIR) not in json.dumps(r) for r in result['records'])
    assert result['records'][0]['matching_keys'] == [key['id']]
    assert result['records'][0]['key_match_status'] == 'candidate'
    assert pyq.get_record('bihar') is None
    assert pyq.local_pdf_path(pyq.get_record('outside-path')) is None
    assert pyq.s3_object_key(base) == 'pyq/ctet-2016-feb-paper-i.pdf'
    with pytest.raises(ValueError, match='Invalid PYQ'):
        pyq.s3_object_key({'id': '../unsafe'})


def test_saved_pdf_checksum_is_checked_and_missing_files_are_not_claimed(dataset):
    _, folder, base, _, write = dataset
    assert pyq.local_pdf_path(base, verify_hash=True).is_file()
    with pytest.raises(ValueError, match='checksum'):
        pyq.local_pdf_path({**base, 'sha256': '0' * 64}, verify_hash=True)
    (folder / 'files/paper.pdf').unlink()
    assert pyq.pyq_catalogue()['counts']['pdfs'] == 0


def test_api_exposes_only_scoped_catalogue_and_validated_pdf_download(database, dataset):
    from app.main import app
    with TestClient(app, raise_server_exceptions=False) as client:
        catalogue = client.get('/api/pyq')
        assert catalogue.status_code == 200
        first = catalogue.json()['records'][0]
        response = client.get(first['download_url'])
        assert response.status_code == 200 and response.content.startswith(b'%PDF-')
        assert response.headers['content-type'] == 'application/pdf'
        assert client.get('/api/pyq/missing/download').status_code == 404
        assert client.get('/api/pyq/up-special-1/download').status_code == 404


def test_pyqs_and_answer_keys_are_catalogued_but_never_free_retrieval_evidence(database, dataset, monkeypatch):
    _, _, base, key, _ = dataset
    with connection() as db:
        for sid, kind in [('up-special-1', 'exam_reference'), ('pyq-' + base['id'], 'pyq_question_paper'), ('normal-reference', 'official_reference')]:
            db.execute('INSERT INTO sources(id,title,path,subjects,kind,status) VALUES(?,?,?,?,?,?)',
                       (sid, sid, 'old.pdf', '["cdp"]', kind, 'indexed'))
            db.execute('INSERT INTO chunks VALUES(?,?,?,?,?)', (sid + ':1', sid, 1, 'Learning inclusion teaching support.', '["cdp"]'))
            db.execute('INSERT INTO chunks_fts VALUES(?,?)', (sid + ':1', 'Learning inclusion teaching support.'))
    assert {r['source_id'] for r in library.search('Learning')} == {'normal-reference'}
    sources = library.discover_sources()
    assert {r['kind'] for r in sources} == {'pyq_question_paper', 'pyq_answer_key'}
    with connection() as db:
        assert db.execute('SELECT COUNT(*) FROM chunks').fetchone()[0] == 1
        assert db.execute("SELECT status FROM sources WHERE id='up-special-1'").fetchone()[0] == 'excluded'
        assert db.execute('SELECT status FROM sources WHERE id=?', ('pyq-' + base['id'],)).fetchone()[0] == 'reference_only'
    visible = library.library_status()['sources']
    assert 'up-special-1' not in {r['id'] for r in visible}
    def no_pdf_extraction(*args, **kwargs):
        pytest.fail('A PYQ or answer key was sent to unrestricted PDF indexing')
    monkeypatch.setattr(library, 'PdfReader', no_pdf_extraction)
    library.build_index(force=True)
    assert {r['source_id'] for r in library.search('Learning')} == {'normal-reference'}


def test_aws_packaging_stages_pyqs_privately_and_filters_old_exam_chunks(database, dataset, tmp_path):
    root, _, base, key, _ = dataset
    with connection() as db:
        for sid, kind in [('up-special-1', 'exam_reference'), ('pyq-' + base['id'], 'pyq_question_paper'), ('normal-reference', 'official_reference')]:
            db.execute('INSERT INTO sources(id,title,path,subjects,kind,status) VALUES(?,?,?,?,?,?)',
                       (sid, sid, 'private/local.pdf', '["cdp"]', kind, 'indexed'))
            db.execute('INSERT INTO chunks VALUES(?,?,?,?,?)', (sid + ':1', sid, 1, 'Learning inclusion teaching support.', '["cdp"]'))
            db.execute('INSERT INTO chunks_fts VALUES(?,?)', (sid + ':1', 'Learning inclusion teaching support.'))
    output = root / 'build/aws'
    info = prepare_aws.export_pyq(output)
    assert info['pdfs'] == 2
    assert (output.parent / 'assets/pyq' / (base['id'] + '.pdf')).is_file()
    assert not list(output.rglob('*.pdf'))
    manifest = json.loads((output / 'resources/09_pyq_dataset/pyq_manifest.json').read_text(encoding='utf-8'))
    assert manifest['records'][0]['path'] == 'files/' + base['id'] + '.pdf'
    index = tmp_path / 'export.sqlite3'
    result = prepare_aws.export_index(database, index)
    assert result['chunks'] == 1
    with sqlite3.connect(index) as db:
        assert db.execute('SELECT source_id FROM chunks').fetchall() == [('normal-reference',)]
        assert db.execute("SELECT COUNT(*) FROM sources WHERE id='up-special-1'").fetchone()[0] == 0
