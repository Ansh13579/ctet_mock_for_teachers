from app.library import LibraryRetriever, readable, search
from app.storage import connection, json_text


def add_source(source_id, subjects, pages):
    with connection() as db:
        db.execute('INSERT INTO sources(id,title,path,subjects,kind,url,status) VALUES(?,?,?,?,?,?,?)', (source_id, source_id.title(), source_id + '.pdf', json_text(subjects), 'official_reference', 'https://example.test/' + source_id, 'indexed'))
        for index, (page, text) in enumerate(pages):
            cid = f'{source_id}:{index}'
            db.execute('INSERT INTO chunks VALUES(?,?,?,?,?)', (cid, source_id, page, text, json_text(subjects)))
            db.execute('INSERT INTO chunks_fts(id,text) VALUES(?,?)', (cid, text))


def test_bm25_retrieval_filters_subjects_and_deduplicates_pages(database):
    add_source('child-learning', ['cdp'], [(2, 'Learning and inclusive education support child development.'), (2, 'Learning activities and assessment in development.'), (3, 'Development is influenced by learning experiences.')])
    add_source('social-learning', ['sst'], [(4, 'Learning history and geography through development projects.')])
    results = search('learning development', subject='cdp', k=6)
    assert len(results) == 2
    assert {row['source_id'] for row in results} == {'child-learning'}
    assert {row['page'] for row in results} == {2, 3}
    assert {row['source_id'] for row in search('learning', subject='sst')} == {'social-learning'}
    assert len(search('the and which')) == 0
    documents = LibraryRetriever(subject='cdp', k=6).invoke('development')
    assert len(documents) == 2
    assert documents[0].metadata.keys() == {'id', 'source_id', 'page', 'title', 'url'}
    assert all(document.metadata['source_id'] == 'child-learning' for document in documents)


def test_hindi_queries_expand_to_available_english_evidence(database):
    add_source('inclusion', ['cdp'], [(1, 'Inclusive education provides access for disability and other needs.')])
    assert search('समावेशी', subject='cdp')[0]['source_id'] == 'inclusion'
    # Punctuation and query operators are treated as data, never raw FTS syntax.
    assert search('" OR -- समावेशी', subject='cdp')[0]['source_id'] == 'inclusion'


def test_scans_and_legacy_font_glyphs_are_not_readable_evidence():
    assert readable('Children learn through activity, discussion and shared experiences. ' * 5)
    assert readable('बच्चे अपने अनुभव और परिवेश से सीखते हैं। ' * 8)
    assert not readable('short text')
    assert not readable('{$}\ufffd' * 100)
