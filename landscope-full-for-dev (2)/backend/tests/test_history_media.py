import dataclasses
import json
from fastapi.testclient import TestClient
import pytest
from app.main import app
from app.services import media
from app.services.listings import normalize_row


def test_history_collapses_unchanged_runs_but_keeps_price_returns():
    row = {'id':1,'externalId':'123','source':'Ру09','area':10,
           'history':[{'id':5,'date':'2026-12-03','amount':100,'basis':'total'},
                      {'id':4,'date':'2026-12-02','amount':100,'basis':'total'},
                      {'id':3,'date':'2026-12-01','amount':90,'basis':'total'},
                      {'id':2,'date':'2026-11-30','amount':100,'basis':'total'}]}
    result=normalize_row(row)
    assert [x['price'] for x in result['history']]==[100,90,100]
    assert result['history'][0]['date']=='2026-12-02'
    assert len(result['history'][0]['screenshotCandidates'])==2
    assert 'history_id=4' in result['history'][0]['screenshotUrl']
    assert len(row['history'])==4


@pytest.fixture
def archive(tmp_path,monkeypatch):
    monkeypatch.setattr(media,'settings',dataclasses.replace(media.settings,media_dir=str(tmp_path)))
    folder=tmp_path/'ru09'/'23'/'123'
    (folder/'history').mkdir(parents=True)
    (folder/'screenshot.png').write_bytes(b'current')
    (folder/'history'/'old.png').write_bytes(b'old-version')
    (folder/'history'/'new.png').write_bytes(b'new-version')
    (folder/'manifest.json').write_text(json.dumps({'screenshots':[
        {'file':'history/old.png','price_history_id':4,'captured_at':'2026-12-01T10:00:00+07:00'},
        {'file':'history/new.png','price_history_id':4,'captured_at':'2026-12-02T10:00:00+07:00'}]}))
    return folder


def test_versioned_screenshot_get_and_head(archive):
    client=TestClient(app)
    url='/api/listing-screenshot?id=123&source=ru09&history_id=4'
    response=client.get(url)
    assert response.status_code==200
    assert response.content==b'new-version'
    assert response.headers['x-screenshot-captured-at']=='2026-12-02T10:00:00+07:00'
    head=client.head(url)
    assert head.status_code==200 and head.content==b''
    assert head.headers['content-length']==str(len(response.content))
    assert client.get('/api/listing-screenshot?id=123&source=ru09').content==b'current'
    assert media.read_screenshot('123','ru09')[0]==b'current'


def test_missing_version_never_uses_current_screenshot(archive):
    assert media.history_screenshot('123','ru09',999) is None
    assert TestClient(app).get('/api/listing-screenshot?id=123&source=ru09&history_id=999').status_code==404


def test_manifest_traversal_is_rejected(archive):
    (archive/'../outside.png').write_bytes(b'outside')
    (archive/'manifest.json').write_text(json.dumps({'screenshots':[{'file':'../outside.png','price_history_id':7}]}))
    assert media.history_screenshot('123','ru09',7) is None


def test_legacy_version_file_without_manifest(archive):
    (archive/'history'/'screenshot-price-20261201100000000000-0000000008.png').write_bytes(b'legacy')
    assert media.history_screenshot('123','ru09',8)[0].read_bytes()==b'legacy'


@pytest.fixture
def cian_archive(tmp_path,monkeypatch):
    monkeypatch.setattr(media,'settings',dataclasses.replace(media.settings,media_dir=str(tmp_path)))
    folder=tmp_path/'cian'/'23'/'123'
    (folder/'history').mkdir(parents=True)
    (folder/'screenshot.png').write_bytes(b'old-guest')
    (folder/'history'/'guest.png').write_bytes(b'old-guest')
    (folder/'history'/'approved.png').write_bytes(b'approved-print')
    return folder


@pytest.mark.parametrize(('format_name','authenticated'), [('legacy',None),('cian-print-v2',True),('cian-print-v3',False)])
def test_cian_rejects_guest_or_old_format(cian_archive,format_name,authenticated):
    (cian_archive/'manifest.json').write_text(json.dumps({'screenshots':[
        {'file':'history/guest.png','price_history_id':4,'format':format_name,'authenticated':authenticated}]}))
    assert media.find_screenshot('123','cian') is None
    assert media.history_screenshot('123','cian',4) is None
    assert media.find_screenshot('123') is None


def test_cian_uses_approved_file_even_if_current_png_is_old(cian_archive):
    entries=[{'file':'history/approved.png','price_history_id':4,'format':'cian-print-v3','authenticated':True},
             {'file':'history/guest.png','price_history_id':4,'format':'legacy'}]
    (cian_archive/'manifest.json').write_text(json.dumps({'current_snapshot':'history/guest.png','screenshots':entries}))
    assert media.find_screenshot('123','cian').read_bytes()==b'approved-print'
    assert media.history_screenshot('123','cian',4)[0].read_bytes()==b'approved-print'


def test_cian_filename_alone_does_not_prove_authorization(cian_archive):
    (cian_archive/'history'/'screenshot-price-20261201100000000000-0000000008.png').write_bytes(b'guest')
    assert media.history_screenshot('123','cian',8) is None


def test_cian_explicit_legacy_url_cannot_bypass_version_selection():
    result=normalize_row({'id':1,'externalId':'123','source':'Циан','history':[
        {'id':4,'date':'2026-12-01','amount':100,'basis':'total','screenshotUrl':'/media/guest.png'}]})
    assert result['history'][0]['screenshotUrl']=='/api/listing-screenshot?id=123&source=cian&history_id=4'
