from conftest import upload


def test_chat_new_conversation_and_history(client, fake_rag):
    upload(client, __import__("conftest").make_pdf(["Stromrechnung 2025 Gesamtkosten"]), "s.pdf")
    q = "Wie hoch war die Stromrechnung 2025? " + "x" * 100
    r = client.post("/api/chat", json={"question": q})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["answer"] == "Antwort [1]" and body["warnings"] == [] and body["message_id"]
    assert body["citations"][0]["id"] == 1
    convs = client.get("/api/conversations").json()
    assert len(convs) == 1 and convs[0]["title"] == " ".join(q.split())[:70] and len(convs[0]["title"]) <= 70
    msgs = client.get(f"/api/conversations/{body['conversation_id']}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert [{k: v for k, v in c.items() if k != "source_status"} for c in msgs[1]["citations"]] == body["citations"]
    assert msgs[1]["citations"][0]["source_status"] == "active" and msgs[0]["citations"] == []

    cid = body["conversation_id"]
    for i in range(4):
        client.post("/api/chat", json={"conversation_id": cid, "question": f"Frage {i}"})
    client.post("/api/chat", json={"conversation_id": cid, "question": "Letzte", "include_history": True})
    _, question, inc, history = fake_rag.calls["answer"][-1]
    assert question == "Letzte" and inc is True and len(history) == 6
    assert history[-1]["role"] == "assistant" and set(history[0]) == {"role", "content"}
    _, _, inc0, hist0 = fake_rag.calls["answer"][-2]
    # Document version scope must not disable conversational context.
    assert inc0 is False and len(hist0) == 6


def test_chat_limits_and_errors(client, fake_rag):
    assert client.post("/api/chat", json={"question": "x" * 4001}).status_code == 422
    assert client.post("/api/chat", json={"question": "   "}).status_code == 422
    assert client.post("/api/chat", json={"question": "ok", "conversation_id": "zzz"}).status_code == 404

    def boom(*a):
        raise RuntimeError("sk-geheimer-schluessel")
    fake_rag.answer_question = boom
    r = client.post("/api/chat", json={"question": "Hallo"})
    assert r.status_code == 502 and "sk-" not in r.text
    assert client.get("/api/conversations").json() == []  # nichts gespeichert


def test_empty_conversation_title_set_by_first_question(client):
    cid = client.post("/api/conversations").json()["id"]
    client.post("/api/chat", json={"conversation_id": cid, "question": "Erste Frage"})
    assert client.get("/api/conversations").json()[0]["title"] == "Erste Frage"


def test_demo_idempotent_and_versioned(client, fake_rag):
    mine = upload(client, __import__("conftest").make_pdf(["Eigenes echtes Dokument mit Text"]), "mein.pdf").json()
    assert client.post("/api/demo").json()["count"] == 4
    assert client.post("/api/demo").json()["count"] == 0
    docs = client.get("/api/documents").json()
    assert len(docs) == 4
    strom = next(d for d in docs if "Strom" in d["title"])
    assert strom["version_count"] == 2 and strom["latest_version"]["number"] == 2
    assert "fiktiv" in strom["title"].lower()
    vs = client.get(f"/api/documents/{strom['id']}/versions").json()
    p2_new = client.get(f"/api/versions/{vs[0]['id']}/pages/2").json()["blocks"]
    p2_old = client.get(f"/api/versions/{vs[1]['id']}/pages/2").json()["blocks"]
    assert any("1.198,60" in b["text"] for b in p2_new) and any("1.248,60" in b["text"] for b in p2_old)
    assert all(v["page_count"] >= 2 for v in vs)
    assert next(d for d in docs if d["id"] == mine["document"]["id"])["version_count"] == 1
    assert len(fake_rag.calls["index"]) == 5


def test_demo_isolated_per_user(client, second_client):
    assert client.post("/api/demo").json()["count"] == 4
    assert second_client.get("/api/documents").json() == []
    assert second_client.post("/api/demo").json()["count"] == 4


def test_generator_output():
    from scripts.generate_demo import generate_demo_documents
    a = generate_demo_documents()
    assert len(a) == 4
    assert all(x["data"].startswith(b"%PDF") for x in a)


def test_chat_surfaces_safe_inference_error(client, fake_rag):
    class InferenceError(Exception):
        pass

    fake_rag.InferenceError = InferenceError

    def limit(*a):
        raise InferenceError("Das Hetzner-Nutzungs- oder Anfragelimit ist erreicht.")

    fake_rag.answer_question = limit
    r = client.post("/api/chat", json={"question": "Hallo"})
    assert r.status_code == 502 and r.json()["detail"] == "Das Hetzner-Nutzungs- oder Anfragelimit ist erreicht."

    def other(*a):
        raise RuntimeError("sk-geheim")

    fake_rag.answer_question = other
    r = client.post("/api/chat", json={"question": "Hallo"})
    assert r.status_code == 502 and "sk-" not in r.text and "Hetzner" not in r.text
