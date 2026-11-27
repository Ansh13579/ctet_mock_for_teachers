from io import BytesIO
import json
import zipfile
from types import SimpleNamespace

import httpx
from pypdf import PdfWriter

from scripts import collect_pyq as collector


def paper_bytes():
    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.write(output)
    return output.getvalue()


def record(**changes):
    return {'id': 'ctet-example', 'exam': 'CTET', 'cycle': '2024-12',
            'exam_date': '2024-12-14', 'paper': 'I', 'kind': 'question_paper',
            'url': 'https://example.test/paper.zip', 'official': True, **changes}


def test_zip_with_uncompressed_pdf_is_not_misclassified_as_pdf(tmp_path, monkeypatch):
    monkeypatch.setattr(collector, 'DATASET', tmp_path / 'dataset')
    monkeypatch.setattr(collector.shutil, 'disk_usage', lambda _: SimpleNamespace(free=2 * 1024**3))
    output = BytesIO()
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_STORED) as archive:
        archive.writestr('Paper-I Eng_Hin HHHH.pdf', paper_bytes())
    body = output.getvalue()
    assert b'%PDF-' in body[:1024]
    local = tmp_path / 'existing.zip'
    local.write_bytes(body)
    rows = collector.collect_one(record(), {record()['url']: local}, 1024 * 1024)
    assert [r['kind'] for r in rows] == ['archive', 'question_paper']
    assert all(r['status'] == 'existing' for r in rows)
    assert rows[1]['paper'] == 'I' and rows[1]['set'] == 'H'
    assert rows[1]['language'] == 'Hindi, English'


def test_ranged_download_is_reassembled_with_validated_offsets():
    body = paper_bytes()
    def respond(request):
        start = 100 if request.headers.get('range') == 'bytes=100-' else 0
        data = body[start:] if start else body[:100]
        end = len(body) - 1 if start else 99
        return httpx.Response(206, content=data, headers={'Content-Range': f'bytes {start}-{end}/{len(body)}'})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert collector.fetch_bytes(client, 'https://example.test/paper.pdf', 10000) == body


def test_scope_rejects_other_tets_future_exams_and_uncertain_identity():
    assert collector.in_scope(record())
    assert collector.in_scope(record(exam='UPTET', cycle='2015', exam_date='2016-02-02'))
    for value in (record(exam='BTET'), record(cycle='SuperTET 2021'),
                  record(exam_date='2026-12-13'), record(verification='quarantined_identity_pending')):
        assert not collector.in_scope(value)


def test_archive_cache_cannot_be_replaced_by_its_last_pdf_member(tmp_path, monkeypatch):
    monkeypatch.setattr(collector, 'ROOT', tmp_path)
    dataset = tmp_path / 'resources/09_pyq_dataset'
    monkeypatch.setattr(collector, 'DATASET', dataset)
    dataset.mkdir(parents=True)
    (tmp_path / 'resources/resource_manifest.json').write_text('[]', encoding='utf-8')
    (dataset / 'archive.zip').write_bytes(b'PK')
    (dataset / 'child.pdf').write_bytes(paper_bytes())
    rows = [record(path='archive.zip'), record(id='child', path='child.pdf', parent_id='ctet-example')]
    (dataset / 'pyq_manifest.json').write_text(json.dumps({'records': rows}), encoding='utf-8')
    assert collector.existing_downloads()[record()['url']] == dataset / 'archive.zip'
