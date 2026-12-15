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


def reasons(result):
    return [c["reason"] for c in result["checks"]]


def test_every_paragraph_is_kept_and_only_verbatim_quotes_pass():
    result = rag._parse_answer(json.dumps({"paragraphs":[
        {"text":"Die Stromkosten betragen 1.198,60 EUR.", "sources":[{"id":1,"quote":"Gesamtkosten: 1.198,60 EUR."}]},
        {"text":"Der Anbieter schenkt dir 500 EUR.","sources":[{"id":1,"quote":"500 EUR Geschenk"}]},
        {"text":"Erfundene Quelle","sources":[{"id":999,"quote":"Gesamtkosten"}]},
        {"text":"Unbelegte\n\nZusatzbehauptung [7]","sources":[]},
        {"text":" ","sources":[]},
    ]}), [source()])
    assert result["answer"].split("\n\n") == [
        "Die Stromkosten betragen 1.198,60 EUR. [1]", "Der Anbieter schenkt dir 500 EUR. [1]",
        "Erfundene Quelle", "Unbelegte\nZusatzbehauptung"]
    assert reasons(result) == ["unchecked", "sources", "sources", "sources"]
    assert {c["status"] for c in result["checks"]} == {"unconfirmed"}
    assert [c["quote"] for c in result["citations"]] == ["Gesamtkosten: 1.198,60 EUR."]
    assert result["warnings"] == []


def test_reference_without_verbatim_quote_opens_the_named_excerpt():
    paragraph = {"text":"Unzulässige Kombination", "sources":[{"id":1,"quote":"Gesamtkosten sind hoch"}, {"id":2,"quote":"Anderes"}]}
    result = rag._parse_answer(json.dumps({"paragraphs":[paragraph]}), [source()])
    assert result["answer"] == "Unzulässige Kombination [1]"
    assert reasons(result) == ["sources"]
    assert result["citations"][0]["quote"] == "" and result["citations"][0]["boxes"] == [[0.1,0.2,0.8,0.3]]
    # A later verbatim quote replaces the unmarked reference in either order.
    exact = {"text":"Kosten 1.198,60 EUR.", "sources":[{"id":1,"quote":"Gesamtkosten: 1.198,60 EUR."}]}
    for order in ([paragraph, exact], [exact, paragraph]):
        cited = rag._parse_answer(json.dumps({"paragraphs":order}), [source()])["citations"]
        assert [c["quote"] for c in cited] == ["Gesamtkosten: 1.198,60 EUR."]


def test_explicit_abstention_and_bad_json():
    assert rag._parse_answer('{"insufficient":true}', [source()]) == {
        "answer": rag.NO_EVIDENCE, "citations": [], "warnings": [], "checks": []}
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
    assert reasons(result) == ["unchecked"]
    paragraph['calculations']=[]
    result=rag._parse_answer(json.dumps({"paragraphs":[paragraph]}),rows)
    assert result['answer']=='Die Differenz beträgt 50,00 EUR. [1] [2]' and reasons(result)==['numbers']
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
    assert reasons(rag._parse_answer(json.dumps({'paragraphs':[paragraph]}),[row]))==['numbers']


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
    assert reasons(result) == ['unchecked']

    paragraph['text'] = 'Es waren 30 Personen eingetragen.'
    doubtful = rag._parse_answer(json.dumps({'paragraphs': [paragraph]}), [row])
    assert doubtful['answer'] == paragraph['text'] + ' [1]'
    assert doubtful['checks'] == [{'status': 'unconfirmed', 'reason': 'numbers'}]


def test_unsupported_number_keeps_its_verbatim_quote_for_review():
    row=source('Gesamtkosten: 1.198,60 EUR. Guthaben: 1,40 EUR.')
    result=rag._parse_answer(json.dumps({'paragraphs':[
        {'text':'Die Kosten sind 1.198,60 EUR.','sources':[{'id':1,'quote':'Gesamtkosten: 1.198,60 EUR.'}]},
        {'text':'Das Guthaben ist 999,00 EUR.','sources':[{'id':1,'quote':'Guthaben: 1,40 EUR.'}]},
    ]}),[row])
    assert reasons(result)==['unchecked','numbers']
    assert result['citations'][0]['quote']=='Gesamtkosten: 1.198,60 EUR. […] Guthaben: 1,40 EUR.'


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
    result = rag._parse_answer(json.dumps({"paragraphs": [paragraph]}), rows)
    assert result["answer"] == "Zusammen 220 EUR. [1] [2]" and reasons(result) == ["calculation"]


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


def answered(monkeypatch, paragraphs, check):
    """Model answer first, then the content check. Returns the result and the check request."""
    calls = []
    def post(endpoint, payload):
        calls.append(payload)
        if len(calls) == 1:
            content = json.dumps({'paragraphs': paragraphs})
            return {'choices':[{'message':{'content':content}}],
                    'usage':{'prompt_tokens':1000,'completion_tokens':100,'total_tokens':1100}}
        return check() if callable(check) else {
            'choices':[{'message':{'content':check}}],
            'usage':{'prompt_tokens':300,'completion_tokens':20,'total_tokens':320}}
    monkeypatch.setattr(rag,'_retrieve',lambda *args:([source(), source('Vertrag verlängert sich, wenn er nicht bis 30.09.2026 gekündigt wird.')],[]))
    monkeypatch.setattr(rag,'_config',lambda:{'chat_model':'fictional-model'})
    monkeypatch.setattr(rag,'_post',post)
    result = rag.answer_question(Mock(spec=['check_access']),'workspace','Ist der Vertrag gekündigt?')
    return result, calls[1:]


PARAGRAPHS = [
    {'text':'Die Kosten betragen 1.198,60 EUR.','sources':[{'id':1,'quote':'Gesamtkosten: 1.198,60 EUR.'}]},
    {'text':'Das Guthaben beträgt 999,00 EUR.','sources':[{'id':1,'quote':'Guthaben: 1,40 EUR.'}]},
    {'text':'Der Vertrag wurde zum 30.09.2026 gekündigt.','sources':[{'id':2,'quote':'nicht bis 30.09.2026 gekündigt wird'}]},
]


def test_content_check_judges_only_rule_checked_paragraphs_against_their_excerpts(monkeypatch):
    verdicts = json.dumps({'statements':[{'id':1,'verdict':'supported'},{'id':'2','verdict':'contradicted'}]})
    result, checks = answered(monkeypatch, PARAGRAPHS, verdicts)
    assert result['checks'] == [{'status':'confirmed','reason':'supported'},
                                {'status':'unconfirmed','reason':'numbers'},
                                {'status':'incorrect','reason':'contradicted'}]
    assert len(result['answer'].split('\n\n')) == 3 and result['warnings'] == []
    sent = json.loads(checks[0]['messages'][1]['content'])
    assert sent['user_question'] == 'Ist der Vertrag gekündigt?'
    assert sent['statements'] == [
        {'id':1,'text':'Die Kosten betragen 1.198,60 EUR.','sources':[1]},
        {'id':2,'text':'Der Vertrag wurde zum 30.09.2026 gekündigt.','sources':[2]}]
    assert [e['id'] for e in sent['source_excerpts']] == [1, 2]
    assert result['chat_usage'] == {'input_tokens':1300,'output_tokens':120,'total_tokens':1420}


@pytest.mark.parametrize('check', [
    'not json', '{"statements":[{"id":1,"verdict":"true"},{"id":9,"verdict":"supported"}]}',
    lambda: (_ for _ in ()).throw(rag.InferenceError('unavailable')), lambda: {'choices': []},
])
def test_failed_content_check_keeps_the_answer_unconfirmed(monkeypatch, check):
    result, _ = answered(monkeypatch, PARAGRAPHS[:1], check)
    assert result['answer'] == 'Die Kosten betragen 1.198,60 EUR. [1]'
    assert result['checks'] == [{'status':'unconfirmed','reason':'unchecked'}]
    assert result['warnings'] == [rag.CHECK_UNAVAILABLE]


def test_content_check_is_skipped_when_no_paragraph_passed_the_rules(monkeypatch):
    result, checks = answered(monkeypatch, PARAGRAPHS[1:2], lambda: pytest.fail('No check call'))
    assert checks == [] and result['checks'] == [{'status':'unconfirmed','reason':'numbers'}]
    assert result['chat_usage'] == {'input_tokens':1000,'output_tokens':100,'total_tokens':1100}


def test_unreported_check_usage_leaves_the_total_unknown(monkeypatch):
    verdict = {'choices':[{'message':{'content':'{"statements":[{"id":1,"verdict":"unsupported"}]}'}}]}
    result, _ = answered(monkeypatch, PARAGRAPHS[:1], lambda: verdict)
    assert result['checks'] == [{'status':'unconfirmed','reason':'unsupported'}]
    assert result['chat_usage'] is None
