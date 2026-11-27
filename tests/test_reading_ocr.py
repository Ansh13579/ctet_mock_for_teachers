import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import config,reading_ocr as ocr


def test_text_quality_detects_scans_legacy_hindi_and_private_glyphs():
    assert ocr.quality_reason('')=='missing_or_sparse_text'
    assert ocr.quality_reason('vH;kl fganh ikB iqLrd ' * 20,hindi=True)=='expected_devanagari_missing_or_legacy_font'
    assert ocr.quality_reason('\ue001'*50+'teacher and learner'*10)=='corrupt_or_private_font_encoding'
    text='बच्चे बातचीत और अनुभव के माध्यम से भाषा सीखते हैं। शिक्षक विविध अवसर देकर भाषा विकास में सहायता करते हैं।'
    assert not ocr.quality_reason(text,hindi=True)


def test_failed_pages_remain_visible_and_are_not_counted_as_success():
    result=ocr.summary({'source_id':'hindi','total_pages':4,'pages':[
        {'page':1,'status':'success','method':'ocr','confidence':.9,'reason':''},
        {'page':2,'status':'needs_review','method':'ocr','confidence':.4,'reason':'low_ocr_confidence'},
        {'page':3,'status':'failed','method':'text','confidence':None,'reason':'page_extraction_failed:RuntimeError'}]})
    assert result['successful_pages']==1 and result['ocr_successful_pages']==1
    assert result['unprocessed_pages']==1 and result['failed_pages']==1 and result['needs_review_pages']==1
    assert [p['page'] for p in result['failed_or_review']]==[2,3]


def test_source_integrity_and_path_scope_are_required(tmp_path,monkeypatch):
    monkeypatch.setattr(config,'ROOT',tmp_path)
    (tmp_path/'resources').mkdir()
    pdf=tmp_path/'resources/source.pdf';pdf.write_bytes(b'%PDF-fixture')
    source={'path':'source.pdf','sha256':hashlib.sha256(pdf.read_bytes()).hexdigest()}
    assert ocr.source_path(source)==pdf
    pdf.write_bytes(b'changed')
    with pytest.raises(ValueError,match='checksum'):
        ocr.source_path(source)
    source['path']='../../outside.pdf'
    with pytest.raises(ValueError,match='outside'):
        ocr.source_path(source)


def test_ocr_cache_uses_source_hash_and_preserves_diagnostics(tmp_path,monkeypatch):
    monkeypatch.setattr(config,'DB',tmp_path/'index.sqlite3')
    monkeypatch.setattr(ocr.shutil,'disk_usage',lambda _:SimpleNamespace(free=1024**3))
    source={'id':'A_H31','sha256':'a'*64}
    target=ocr.cache_path(source);target.parent.mkdir()
    payload={'source_id':'A_H31','sha256':source['sha256'],'total_pages':1,'pages':[]}
    ocr._save(target,payload)
    assert json.loads(target.read_text(encoding='utf-8'))==payload
    assert not target.with_suffix('.json.tmp').exists()
    assert ocr.cache_path({**source,'sha256':'b'*64})!=target
    with pytest.raises(ValueError):
        ocr.cache_path({**source,'id':'../escape'})


def test_ocr_filters_low_confidence_text_and_closes_rendered_images(monkeypatch):
    from PIL import Image
    from app.paper_extraction import Line
    class Bitmap:
        closed=False
        def to_pil(self):return Image.new('RGB',(40,40),'white')
        def close(self):self.closed=True
    bitmap=Bitmap()
    class Page:
        def get_size(self):return (40,40)
        def render(self,**kw):return bitmap
    good='बच्चे अनुभव और बातचीत से भाषा सीखते हैं।'
    monkeypatch.setattr(ocr,'ocr_lines',lambda *a,**kw:[Line(good,1,[0,0,40,20],.9,'ocr'),Line('unreadable garbage',1,[0,0,40,20],.2,'ocr')])
    lines,text,confidence=ocr._ocr(Page(),1,2.5,3)
    assert good in text and 'garbage' not in text
    assert len(lines)==2 and confidence==.9 and bitmap.closed
