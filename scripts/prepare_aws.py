"""Prepare a secret-free Lambda source bundle and a retrieval-only SQLite index.

This script performs no AWS calls and never reads .env. The source database is
opened read-only; only retrieval content and approved question pairs are exported,
never attempts or user data.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import re
import ast

ROOT = Path(__file__).resolve().parents[1]
SOURCE_COLUMNS = ('id', 'title', 'path', 'subjects', 'kind', 'url', 'pages',
                  'indexed_pages', 'chunks', 'status', 'note')
CHUNK_COLUMNS = ('id', 'source_id', 'page', 'text', 'subjects')


def schema_from(module):
    # Read the static schema without importing app.config or the user's .env.
    tree = ast.parse((Path(__file__).resolve().parents[1]/'app'/module).read_text(encoding='utf-8'))
    return next(ast.literal_eval(node.value) for node in tree.body if isinstance(node,ast.Assign)
                and any(isinstance(t,ast.Name) and t.id=='SCHEMA' for t in node.targets))


def export_reviewed_questions(incoming, outgoing, assets):
    outgoing.executescript(schema_from('question_dataset.py'))
    if not incoming.execute("SELECT 1 FROM sqlite_master WHERE name='extracted_questions'").fetchone():
        return 0
    questions = incoming.execute("SELECT * FROM extracted_questions WHERE status='approved'").fetchall()
    dids = set()
    has_gsm8k = False
    for row in questions:
        q = json.loads(row['payload'])
        if (q.get('provenance') in ('original_practice','licensed_practice')
                and q.get('official') is False and q.get('answer_reference')):
            has_gsm8k |= q.get('provenance') == 'licensed_practice' and q.get('license') == 'MIT'
            continue
        dids.add(row['document_id'])
        evidence = q.get('answer_evidence') or {}
        dids.update(m['document_id'] for m in evidence.get('matches',[]) if m.get('document_id'))
    documents = assets/'dataset'
    documents.mkdir(parents=True,exist_ok=True)
    if has_gsm8k:
        license_file = Path(__file__).resolve().parents[1] / 'resources/licensed_practice/GSM8K-LICENSE.txt'
        shutil.copy2(license_file,documents/license_file.name)
    for did in sorted(dids):
        row = incoming.execute('SELECT * FROM paper_documents WHERE id=?',(did,)).fetchone()
        if not row or not re.fullmatch('[a-f0-9]{32}',did):
            raise ValueError('A reviewed question has no valid source document.')
        path = Path(row['path']).resolve()
        allowed = (Path(incoming.execute('PRAGMA database_list').fetchone()['file']).parent/'dataset_uploads').resolve()
        if allowed not in path.parents or not path.is_file():
            raise ValueError('A reviewed source is missing or outside the managed upload directory.')
        if hashlib.sha256(path.read_bytes()).hexdigest()!=row['sha256']:
            raise ValueError('A reviewed source checksum has changed; review it again before deployment.')
        filename = did+path.suffix.lower()
        destination = documents/filename
        if not destination.is_file() or hashlib.sha256(destination.read_bytes()).hexdigest()!=row['sha256']:
            shutil.copy2(path,destination)
        values = dict(row)
        values.update(path='dataset/'+filename,error=None)
        outgoing.execute('INSERT INTO paper_documents VALUES('+','.join('?'*len(row))+')',tuple(values[k] for k in row.keys()))
    for row in questions:
        outgoing.execute('INSERT INTO extracted_questions VALUES('+','.join('?'*len(row))+')',tuple(row))
        q = json.loads(row['payload'])
        # Same search representation as the runtime, without loading app modules.
        text = ' '.join(str(q.get(k) or '') for k in ('question','subject','topic','explanation'))
        outgoing.execute('INSERT INTO extracted_fts(id,text) VALUES(?,?)',(row['id'],text))
        vector = incoming.execute('SELECT * FROM question_vectors WHERE question_id=?',(row['id'],)).fetchone()
        if vector:
            outgoing.execute('INSERT INTO question_vectors VALUES(?,?,?,?)',tuple(vector))
    if incoming.execute("SELECT 1 FROM sqlite_master WHERE name='question_duplicate_decisions'").fetchone():
        outgoing.executemany('INSERT INTO question_duplicate_decisions VALUES(?,?,?)', [
            tuple(row) for row in incoming.execute('SELECT * FROM question_duplicate_decisions')])
    return len(questions)


def export_reading(incoming, outgoing, assets, semantic=False):
    from pypdf import PdfReader, PdfWriter

    outgoing.executescript(schema_from('reading.py'))
    if not incoming.execute("SELECT 1 FROM sqlite_master WHERE name='ncert_chapters'").fetchone():
        return 0
    resource_root = (ROOT / 'resources').resolve()
    chapter_root = resource_root / '10_ncert_chapters'
    pdfs = assets / 'reading'
    pdfs.mkdir(exist_ok=True)
    count = 0
    for row in incoming.execute('SELECT id,payload,content_hash FROM ncert_chapters ORDER BY id'):
        record = json.loads(row['payload'])
        cid = row['id']
        if record.get('verification_status', record.get('status')) != 'verified' or record.get('id') != cid:
            continue
        sections = incoming.execute('SELECT * FROM ncert_sections WHERE chapter_id=? ORDER BY page,id',(cid,)).fetchall()
        if not sections:
            continue
        value = record.get('file') or record.get('local_path')
        if not value:
            continue
        path = Path(value)
        if not path.is_absolute():
            path = (ROOT if path.parts[0] == 'resources' else chapter_root) / path
        path = path.resolve()
        authoritative = record.get('kind') == 'authoritative_reference'
        if not path.is_relative_to(resource_root if authoritative else chapter_root) or not path.is_file() or path.suffix.lower() != '.pdf':
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != record.get('sha256'):
            continue
        start = record['page_start'] if authoritative else 1
        end = record['page_end'] if authoritative else None
        if authoritative and (type(start) is not int or type(end) is not int or not 1 <= start <= end):
            continue
        key = hashlib.sha256(f'{cid}:{digest}:{start}:{end}'.encode()).hexdigest() + '.pdf'
        destination = pdfs / key
        if not destination.is_file() or not destination.stat().st_size:
            temporary = destination.with_suffix('.building')
            if authoritative:
                reader = PdfReader(path)
                if end > len(reader.pages):
                    continue
                writer = PdfWriter()
                writer.append(reader, pages=(start-1,end), import_outline=False)
                with temporary.open('wb') as target:
                    writer.write(target)
            else:
                shutil.copy2(path,temporary)
            temporary.replace(destination)
        record['reading_asset'] = 'reading/' + key
        outgoing.execute('INSERT INTO ncert_chapters VALUES(?,?,?)',(cid,json.dumps(record,ensure_ascii=False),row['content_hash']))
        outgoing.executemany('INSERT INTO ncert_sections VALUES(?,?,?,?,?)',[tuple(s) for s in sections])
        if semantic:
            ids = {s['id'] for s in sections} | {cid}
            marks = ','.join('?' for _ in ids)
            outgoing.executemany('INSERT INTO ncert_vectors VALUES(?,?,?,?)', incoming.execute(
                f'SELECT * FROM ncert_vectors WHERE section_id IN ({marks})', tuple(ids)))
        count += 1
    return count


def workspace_destination(value: str) -> Path:
    path = (ROOT / value).resolve()
    if ROOT not in path.parents or path == ROOT:
        raise ValueError('The output directory must be a subdirectory of this workspace.')
    if path.parts[-1] in ('app', 'web', 'resources', 'data', 'scripts', 'infra', 'tests'):
        raise ValueError('Use a separate build directory, not an application/data directory.')
    return path


def export_index(source: Path, destination: Path, semantic=False) -> dict:
    if not source.is_file():
        raise ValueError('No indexed database found. Run scripts/index_library.py first.')
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Write a fresh file and atomically replace only our own generated artifact.
    temporary = destination.with_suffix('.building.sqlite3')
    if temporary.exists():
        temporary.unlink()
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as incoming:
        incoming.row_factory = sqlite3.Row
        incoming.execute('BEGIN')
        with closing(sqlite3.connect(temporary)) as outgoing:
            outgoing.executescript('''
                CREATE TABLE sources (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, path TEXT NOT NULL,
                    subjects TEXT NOT NULL, kind TEXT NOT NULL, url TEXT,
                    pages INTEGER DEFAULT 0, indexed_pages INTEGER DEFAULT 0,
                    chunks INTEGER DEFAULT 0, status TEXT DEFAULT 'pending', note TEXT DEFAULT ''
                );
                CREATE TABLE chunks (
                    id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id),
                    page INTEGER NOT NULL, text TEXT NOT NULL, subjects TEXT NOT NULL
                );
                CREATE VIRTUAL TABLE chunks_fts USING fts5(id UNINDEXED,text, tokenize='unicode61');
            ''')
            sources = incoming.execute('SELECT ' + ','.join(SOURCE_COLUMNS) + " FROM sources WHERE status!='excluded' AND kind NOT IN ('excluded_exam','exam_reference') AND id NOT IN ('up-special-1','up-special-2')").fetchall()
            # The cloud only needs a source ID; remove all local filenames/paths.
            def exported_source(row):
                values = dict(row)
                values['path'] = ''
                if values['kind'] in ('pyq_question_paper', 'pyq_answer_key'):
                    values.update(status='reference_only', chunks=0, indexed_pages=0)
                return tuple(values[column] for column in SOURCE_COLUMNS)
            outgoing.executemany('INSERT INTO sources VALUES (' + ','.join('?' * len(SOURCE_COLUMNS)) + ')',
                                 [exported_source(row) for row in sources])
            cursor = incoming.execute('SELECT ' + ','.join('c.' + c for c in CHUNK_COLUMNS) + " FROM chunks c JOIN sources s ON c.source_id=s.id WHERE s.status!='excluded' AND s.kind NOT IN ('pyq_question_paper','pyq_answer_key','excluded_exam','exam_reference') AND s.id NOT IN ('up-special-1','up-special-2')")
            chunk_count = 0
            while rows := cursor.fetchmany(500):
                outgoing.executemany('INSERT INTO chunks VALUES (?,?,?,?,?)', [tuple(r) for r in rows])
                outgoing.executemany('INSERT INTO chunks_fts(id,text) VALUES (?,?)', [(r['id'], r['text']) for r in rows])
                chunk_count += len(rows)
            if not chunk_count:
                raise ValueError('The library contains no readable chunks. Index PDFs before preparing AWS assets.')
            question_count = export_reviewed_questions(incoming,outgoing,destination.parent)
            reading_count = export_reading(incoming,outgoing,destination.parent,semantic)
            outgoing.execute('PRAGMA user_version=1')
            outgoing.commit()
            outgoing.execute('VACUUM')
            if outgoing.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('Exported retrieval index failed its integrity check.')
    temporary.replace(destination)
    return {'sources': len(sources), 'chunks': chunk_count,
            'reviewed_questions':question_count,'reading_chapters':reading_count,
            'bytes': destination.stat().st_size,
            'sha256': hashlib.sha256(destination.read_bytes()).hexdigest()}


def export_pyq(output: Path) -> dict:
    """Stage PYQ PDFs for the private bucket, never the Lambda/web code bundle.

    Deliberately uses only the standard library; importing app.config here would
    load the user's .env. This packaging command never needs those credentials.
    """
    dataset = ROOT / 'resources/09_pyq_dataset'
    source = dataset / 'pyq_manifest.json'
    empty = {'version': 1, 'as_of': '2026-11-22', 'records': [], 'coverage': []}
    manifest = json.loads(source.read_text(encoding='utf-8')) if source.is_file() else empty
    if not isinstance(manifest, dict) or not isinstance(manifest.get('records'), list):
        raise ValueError('The PYQ manifest must contain a records list.')
    records, staged = [], set()
    assets = output.parent / 'assets'
    pdfs = assets / 'pyq'
    pdfs.mkdir(parents=True, exist_ok=True)
    for original in manifest['records']:
        record = dict(original)
        if str(record.get('verification', '')).startswith('quarantined') or record.get('status') == 'quarantined':
            continue
        if record.get('exam') not in ('CTET', 'UPTET') or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,149}', str(record.get('id', ''))):
            continue
        if record.get('kind') not in ('question_paper', 'answer_key', 'archive'):
            continue
        label = ' '.join(str(record.get(field, '')) for field in ('cycle', 'title')).lower()
        if any(word in label for word in ('special tet', 'special-tet', 'super tet', 'supertet')):
            continue
        if record.get('exam_date'):
            try:
                exam_date = date.fromisoformat(record['exam_date'])
            except (TypeError, ValueError):
                continue
            if not 2016 <= exam_date.year <= 2026 or exam_date > date(2026, 11, 22):
                continue
        else:
            years = re.findall(r'(?<!\d)(20\d{2})(?!\d)', str(record.get('cycle', '')))
            if not years or not 2016 <= int(years[-1]) <= 2026:
                continue
        path = record.get('path')
        if path:
            if not isinstance(path, str) or '\\' in path or ':' in path or any(part in ('', '.', '..') for part in path.split('/')):
                raise ValueError('The PYQ manifest has an unsafe file path.')
            local = (dataset / path).resolve()
            if dataset.resolve() not in local.parents:
                raise ValueError('A PYQ file resolves outside the dataset directory.')
            if record.get('status') in ('downloaded', 'existing') and local.suffix.lower() == '.pdf':
                if not local.is_file():
                    raise ValueError(f'Missing PYQ PDF: {record["id"]}')
                digest = hashlib.sha256(local.read_bytes()).hexdigest()
                if record.get('sha256') and record['sha256'] != digest:
                    raise ValueError(f'PYQ checksum mismatch: {record["id"]}')
                destination = pdfs / (record['id'] + '.pdf')
                if not destination.is_file() or hashlib.sha256(destination.read_bytes()).hexdigest() != digest:
                    temporary = destination.with_suffix('.staging')
                    temporary.unlink(missing_ok=True)
                    try:
                        os.link(local, temporary)
                    except OSError:
                        if shutil.disk_usage(pdfs).free < local.stat().st_size + 128 * 1024 * 1024:
                            raise ValueError('Not enough space to stage PYQ files on this filesystem.') from None
                        shutil.copy2(local, temporary)
                    # Replace the staging entry without modifying the original
                    # inode, which may already be shared through a hard link.
                    temporary.replace(destination)
                record['sha256'] = digest
                record['path'] = 'files/' + record['id'] + '.pdf'
                staged.add(destination.name)
            else:
                # Parent ZIPs remain audit/source links; only PDFs are served.
                record['path'] = None
        records.append(record)
    # These are generated, flat PDF artifacts only. Never recursively delete.
    for stale in pdfs.glob('*.pdf'):
        if stale.name not in staged:
            stale.unlink()
    exported = {**manifest, 'records': records}
    package_dir = output / 'resources/09_pyq_dataset'
    package_dir.mkdir(parents=True, exist_ok=True)
    text = json.dumps(exported, ensure_ascii=False, indent=2)
    (package_dir / 'pyq_manifest.json').write_text(text, encoding='utf-8')
    (assets / 'pyq_manifest.json').write_text(text, encoding='utf-8')
    return {'records': len(records), 'pdfs': len(staged), 'directory': str(pdfs)}


def prepare(output: Path, source_db: Path, skip_index: bool = False, semantic: bool = False) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    marker = output / '.ctet-aws-build'
    # Refuse an arbitrary pre-existing folder. Never recursively delete a path.
    if any(output.iterdir()) and not marker.is_file():
        raise ValueError('Output is not an existing CTET build directory. Choose a new empty directory.')
    marker.write_text('Generated AWS package; no credentials or user history.\n', encoding='utf-8')
    app_dir = output / 'app'
    app_dir.mkdir(exist_ok=True)
    expected = {p.name for p in (ROOT / 'app').glob('*.py')}
    for stale in app_dir.glob('*.py'):
        if stale.name not in expected:
            stale.unlink()
    for path in (ROOT / 'app').glob('*.py'):
        shutil.copy2(path, app_dir / path.name)
    requirements = []
    for line in (ROOT / 'requirements.txt').read_text(encoding='utf-8').splitlines():
        if line.strip() and not line.lstrip().startswith('#') and not line.lower().startswith(('pytest', 'playwright')):
            requirements.append(line)
    if semantic:
        requirements.extend(line for line in (ROOT/'requirements-semantic.txt').read_text(encoding='utf-8').splitlines() if line.strip() and not line.lstrip().startswith('#'))
    (output / 'requirements.txt').write_text('\n'.join(requirements) + '\n', encoding='utf-8')
    resources = output / 'resources'
    resources.mkdir(exist_ok=True)
    shutil.copy2(ROOT / 'resources/resource_manifest.json', resources / 'resource_manifest.json')
    for name in ('starter_hindi.json', 'reviewed_hindi.json'):
        if (ROOT / 'resources' / name).is_file():
            shutil.copy2(ROOT / 'resources' / name, resources / name)
    # Some imports mount the local static directory; the deployed UI itself is
    # served by S3/CloudFront. Keeping these public files is small and harmless.
    web = output / 'web'
    web.mkdir(exist_ok=True)
    for name in ('index.html', 'app.js', 'dataset.js', 'i18n.js', 'styles.css'):
        shutil.copy2(ROOT / 'web' / name, web / name)
    if (ROOT / 'web/learning.js').is_file():
        shutil.copy2(ROOT / 'web/learning.js', web / 'learning.js')
    if (ROOT / 'web/reading.js').is_file():
        shutil.copy2(ROOT / 'web/reading.js', web / 'reading.js')
    if (ROOT / 'web/vendor').is_dir():
        shutil.copytree(ROOT / 'web/vendor', web / 'vendor', dirs_exist_ok=True)
    result = {'code_directory': str(output), 'index': None, 'pyq': export_pyq(output)}
    if semantic:
        # Model weights remain private assets, outside the Lambda zip size limit.
        model = ROOT/'data/embedding_model'
        assets = output.parent/'assets/embedding_model'
        for filename in ('tokenizer.json','onnx/model_quantized.onnx'):
            source = model/filename
            if not source.is_file():
                raise ValueError('Download the multilingual embedding model before preparing --semantic.')
            target = assets/filename
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(source,target)
    if not skip_index:
        index_path = output.parent / 'assets/index.sqlite3'
        result['index'] = export_index(source_db, index_path, semantic)
        result['index']['path'] = str(index_path)
        (index_path.parent / 'index-manifest.json').write_text(json.dumps(result['index'], indent=2), encoding='utf-8')
    policy = ROOT / 'resources/10_ncert_chapters/syllabus_map.json'
    if policy.is_file():
        (resources / '10_ncert_chapters').mkdir(exist_ok=True)
        shutil.copy2(policy,resources / '10_ncert_chapters/syllabus_map.json')
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--output', default='build/aws')
    output.add_argument('--build-root', type=Path, help='Use a dedicated build directory, including on another drive.')
    parser.add_argument('--source-db', type=Path, default=ROOT / 'data/ctet.sqlite3')
    parser.add_argument('--skip-index', action='store_true', help='Prepare code only; generation remains unavailable until an index is uploaded.')
    parser.add_argument('--semantic',action='store_true',help='Include CPU semantic dependencies and stage model weights for private S3.')
    args = parser.parse_args()
    try:
        destination = (args.build_root.resolve() / 'aws' if args.build_root else workspace_destination(args.output))
        result = prepare(destination, args.source_db.resolve(), args.skip_index,args.semantic)
    except (ValueError, sqlite3.Error) as exc:
        parser.exit(1, str(exc) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
