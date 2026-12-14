"""Grounding and retrieval invariants, independent of live provider responses."""
from unittest.mock import Mock
import json

import pytest

from backend import rag
from backend.evidence import mentions
from conftest import fresh_connection


def source(text="Gesamtkosten: 1.198,60 EUR. Guthaben: 1,40 EUR."):
    return {"document_id":"doc", "version_id":"version", "title":"Strom", "version":2,
            "page":2, "text":text, "boxes":"[[0.1,0.2,0.8,0.3]]", "is_latest":1}


def test_sources_require_verbatim_quote_and_known_id():
    result = rag._parse_answer(json.dumps({"paragraphs":[
        {"text":"Die Stromkosten betragen 1.198,60 EUR.", "sources":[{"id":1,"quote":"Gesamtkosten: 1.198,60 EUR."}]},
        {"text":"Der Anbieter schenkt dir 500 EUR.","sources":[{"id":1,"quote":"500 EUR Geschenk"}]},
        {"text":"Erfundene Quelle","sources":[{"id":999,"quote":"Gesamtkosten"}]},
        {"text":"Unbelegte Zusatzbehauptung","sources":[]},
    ]}), [source()])
    assert result["answer"] == "Die Stromkosten betragen 1.198,60 EUR. [1]"
    assert len(result["citations"]) == 1
    assert result["warnings"]


def test_one_invalid_reference_discards_entire_paragraph():
    result = rag._parse_answer(json.dumps({"paragraphs":[{"text":"Unzulässige Kombination", "sources":[
        {"id":1,"quote":"Gesamtkosten"}, {"id":2,"quote":"Anderes"}]}]}), [source()])
    assert result["answer"] == rag.NO_EVIDENCE
    assert result["citations"] == []


def test_explicit_abstention_and_bad_json():
    assert rag._parse_answer('{"insufficient":true}', [source()])["citations"] == []
    with pytest.raises(rag.InferenceError):
        rag._parse_answer("not json", [source()])


def test_retrieval_filters_owner_and_versions(monkeypatch):
    db = fresh_connection()
    for uid in ("alice", "bob"):
        db.execute("INSERT INTO users(id,email,password_hash,created_at) VALUES(?,?,?,?)", (uid, uid+"@test.de", "x", "2025"))
        db.execute("INSERT INTO workspaces(id,name,created_at) VALUES(?,?,?)", ("ws-"+uid, "W", "2025"))
        db.execute("INSERT INTO documents(id,user_id,title,created_at,workspace_id) VALUES(?,?,?,?,?)", (uid,uid,"Stromabrechnung","2025","ws-"+uid))
        for n in (1,2):
            vid=uid+str(n)
            db.execute("INSERT INTO versions(id,document_id,number,filename,file_path,mime_type,sha256,page_count,created_at) VALUES(?,?,?,?,?,?,?,?,?)", (vid,uid,n,"a.pdf","/test","application/pdf",str(n),1,"2025"))
            db.execute("INSERT INTO chunks(id,version_id,page,text,boxes,embedding) VALUES(?,?,?,?,?,?)", (vid,vid,1,"Stromabrechnung 2025 Gesamtkosten 100 Euro.","[]",None))
    rows,_ = rag._retrieve(db,"ws-alice","Stromabrechnung 2025",False,[])
    assert {r["version_id"] for r in rows} == {"alice2"}
    rows,_ = rag._retrieve(db,"ws-alice","Stromabrechnung 2025",True,[])
    assert {r["version_id"] for r in rows} == {"alice1","alice2"}
    rows,_ = rag._retrieve(db,"ws-alice","Raketenantrieb",False,[])
    assert rows == []
    db.close()


def test_provider_exceptions_do_not_expose_authorization(monkeypatch):
    import httpx
    monkeypatch.setenv("HETZNER_INFERENCE_TOKEN", "fake-token-for-test")
    def broken(*args, **kwargs):
        raise httpx.LocalProtocolError("secret authorization header")
    monkeypatch.setattr(rag.httpx,"post",broken)
    with pytest.raises(rag.InferenceError) as err:
        rag._post("/embeddings",{})
    assert "secret" not in str(err.value)
    assert "fake-token" not in str(err.value)


def test_computed_numbers_require_verified_operands_and_relevant_result():
    rows=[source("Alte Kosten: 1.248,60 EUR."),source("Neue Kosten: 1.198,60 EUR.")]
    refs=[{"id":1,"quote":"Alte Kosten: 1.248,60 EUR."},{"id":2,"quote":"Neue Kosten: 1.198,60 EUR."}]
    calculation={"operation":"subtract","values":[{"source":1,"amount":"1248.60"},{"source":2,"amount":"1198.60"}]}
    paragraph={"text":"Die Differenz beträgt 50,00 EUR.","sources":refs,"calculations":[calculation]}
    result=rag._parse_answer(json.dumps({"paragraphs":[paragraph]}),rows)
    assert "1.248,60 − 1.198,60 = 50,00 EUR" in result['answer']
    paragraph['calculations']=[]
    assert rag._parse_answer(json.dumps({"paragraphs":[paragraph]}),rows)['answer']==rag.NO_EVIDENCE
    paragraph['text']='Die neuen Kosten betragen 1.198,60 EUR.'
    paragraph['calculations']=[calculation]
    assert 'Berechnung:' not in rag._parse_answer(json.dumps({"paragraphs":[paragraph]}),rows)['answer']


def test_date_tokens_keep_full_year_and_reject_wrong_decade_digit():
    from datetime import date
    value, = mentions('12.06.2025')
    assert value.kind == "date" and value.value == date(2025, 6, 12)
    row=source('Rechnungsdatum: 12.06.2025. Kosten: 250,00 EUR.')
    row['title']='Rechnung'
    paragraph={'text':'Im Juni 2025 wurden 250,00 EUR berechnet.','sources':[{'id':'1','quote':'Rechnungsdatum: 12.06.2025.'}]}
    assert '250,00' in rag._parse_answer(json.dumps({'paragraphs':[paragraph]}),[row])['answer']
    paragraph['text']='Im Juni 2029 wurden 250,00 EUR berechnet.'
    assert rag._parse_answer(json.dumps({'paragraphs':[paragraph]}),[row])['citations']==[]


def test_ocr_numbers_touching_words_preserve_full_numbers_and_dates():
    from decimal import Decimal
    from datetime import date
    text = ('Über300Personen,davon50Kinder. den09.06.2026 '
            'Beitrag60,00Euro;unter16Jahren15,00Euro;Nummer54321.')
    values = list(mentions(text))
    assert [v.value for v in values] == [300, 50, date(2026, 6, 9), 60, 16, 15, 54321]
    assert all(text[v.start:v.end] for v in values)
    assert Decimal(100) not in [v.value for v in mentions('1 00 Euro und 1O0 Euro')]
    assert Decimal(2026) not in [v.value for v in mentions('Kennung12026X')]


def test_ocr_spacing_does_not_discard_an_entire_grounded_answer():
    row = source('Musterort,den09.06.2026. Bisherhabensichüber300Personen,davon50Kinder,eingetragen. '
                 'DerBeitragbeträgt60,00Euro;unter16Jahren15,00Euro.')
    row['title'] = 'Mitgliedschaft'
    paragraph = {'text': 'Am 09.06.2026 waren über 300 Personen, davon 50 Kinder, eingetragen. '
                        'Der Beitrag beträgt 60 Euro, für Mitglieder unter 16 Jahren 15 Euro.',
                 'sources': [{'id': 1, 'quote': row['text']}]}
    result = rag._parse_answer(json.dumps({'paragraphs': [paragraph]}), [row])
    assert result['answer'] == paragraph['text'] + ' [1]'
    assert len(result['citations']) == 1
    assert result['warnings'] == []

    paragraph['text'] = 'Es waren 30 Personen eingetragen.'
    rejected = rag._parse_answer(json.dumps({'paragraphs': [paragraph]}), [row])
    assert rejected['answer'] == rag.NO_EVIDENCE
    assert rejected['citations'] == []
    assert 'nicht belegten Zahlen' in rejected['warnings'][0]


def test_rejected_paragraph_does_not_pollute_kept_citation():
    row=source('Gesamtkosten: 1.198,60 EUR. Guthaben: 1,40 EUR.')
    result=rag._parse_answer(json.dumps({'paragraphs':[
        {'text':'Die Kosten sind 1.198,60 EUR.','sources':[{'id':1,'quote':'Gesamtkosten: 1.198,60 EUR.'}]},
        {'text':'Das Guthaben ist 999,00 EUR.','sources':[{'id':1,'quote':'Guthaben: 1,40 EUR.'}]},
    ]}),[row])
    assert result['citations'][0]['quote']=='Gesamtkosten: 1.198,60 EUR.'


def test_repeated_quote_preserves_other_passages():
    row=source()
    a={'id':1,'quote':'Gesamtkosten: 1.198,60 EUR.'}
    b={'id':1,'quote':'Guthaben: 1,40 EUR.'}
    result=rag._parse_answer(json.dumps({'paragraphs':[
        {'text':'Kosten: 1.198,60 EUR; Guthaben: 1,40 EUR.','sources':[a,b]},
        {'text':'Die Kosten betragen 1.198,60 EUR.','sources':[a]},
    ]}),[row])
    assert 'Guthaben: 1,40 EUR.' in result['citations'][0]['quote']


def test_ocr_quote_maps_only_matching_lines():
    row=source('Text oben\nGuthaben: 1,40 EUR.\nText unten')
    row['lines']=json.dumps([{'text':'Text oben','rect':[0,0,.8,.1]}, {'text':'Guthaben: 1,40 EUR.','rect':[0,.2,.8,.3]}, {'text':'Text unten','rect':[0,.4,.8,.5]}])
    assert rag._quote_boxes(row,'Guthaben: 1,40 EUR.') == [[0,.2,.8,.3]]


def test_sum_must_not_add_multiple_versions_of_one_document():
    rows = [source("Kosten: 100,00 EUR."), source("Kosten: 120,00 EUR.")]
    rows[0]['version_id'] = 'v1'
    rows[1]['version_id'] = 'v2'
    paragraph = {
        "text": "Zusammen 220 EUR.",
        "sources": [{"id": n, "quote": r["text"]} for n, r in enumerate(rows, 1)],
        "calculations": [{"operation": "sum", "values": [
            {"source": 1, "amount": "100"}, {"source": 2, "amount": "120"}
        ]}],
    }
    assert rag._parse_answer(json.dumps({"paragraphs": [paragraph]}), rows)["answer"] == rag.NO_EVIDENCE


def test_answer_retains_actual_chat_usage_even_when_no_citation_is_accepted(monkeypatch):
    monkeypatch.setattr(rag,'_retrieve',lambda *args:([source()],[]))
    monkeypatch.setattr(rag,'_config',lambda:{'chat_model':'fictional-model'})
    monkeypatch.setattr(rag,'_post',lambda *args:{
        'choices':[{'message':{'content':json.dumps({'insufficient':True,'paragraphs':[]})}}],
        'usage':{'prompt_tokens':1200,'completion_tokens':80,'total_tokens':1280}})
    result=rag.answer_question(Mock(spec=['check_access']),'workspace','Question')
    assert result['answer']==rag.NO_EVIDENCE
    assert result['chat_usage']=={'input_tokens':1200,'output_tokens':80,'total_tokens':1280}


def test_no_retrieved_sources_uses_no_chat_tokens(monkeypatch):
    monkeypatch.setattr(rag,'_retrieve',lambda *args:([],[]))
    monkeypatch.setattr(rag,'_post',lambda *args:pytest.fail('No chat call without sources'))
    result=rag.answer_question(Mock(spec=['check_access']),'workspace','Question')
    assert result['chat_usage']=={'input_tokens':0,'output_tokens':0,'total_tokens':0}
