"""REQ-BE-140 .. 148: voice data collection, the page 'AI trainen', and the intents given to the AI buddy.

The voice turns run as in test_voice.py: a test client plays the device, Gemini and the speech services are
fakes.
"""

import json
import threading
from datetime import timedelta

import pytest

from app.database import SessionLocal
from app.models import AiCall, VoiceTurn
from app.services import ai_buddy, ai_monitoring
from app.services.voice import data as voice_data
from app.services.voice import session as voice_session
from tests import test_voice
from tests.test_voice import SECOND, browser, connect, opened, say, until_done, voice_token

# The voice tests' fixtures: the AI buddy and voice switched on, fake Gemini, fake speech services
voice = test_voice.voice
gemini = test_voice.gemini
fake_speech = test_voice.fake_speech


@pytest.fixture
def collecting(client, admin_headers, voice):
    response = client.put(
        "/api/admin/voice/data",
        headers=admin_headers,
        json={"collect_enabled": True, "consent": True, "sample_percent": 0, "retention_days": 180},
    )
    assert response.status_code == 200, response.text
    yield
    client.put(
        "/api/admin/voice/data",
        headers=admin_headers,
        json={"collect_enabled": False, "sample_percent": 5, "retention_days": 180},
    )
    client.delete("/api/admin/voice/data", headers=admin_headers)


@pytest.fixture
def trainer(client, admin_headers, make_user):
    person, headers = make_user("Trainer")
    response = client.put(
        f"/api/admin/users/{person['id']}/ai-training", headers=admin_headers, json={"can_train_ai": True}
    )
    assert response.status_code == 200, response.text
    return headers


def turns(person_id: int | None = None) -> list[VoiceTurn]:
    db = SessionLocal()
    try:
        query = db.query(VoiceTurn)
        if person_id is not None:
            query = query.filter(VoiceTurn.person_id == person_id)
        found = query.order_by(VoiceTurn.id).all()
        for t in found:
            db.expunge(t)
        return found
    finally:
        db.close()


def reasons(turn: VoiceTurn) -> set[str]:
    return {r for r in turn.reasons.split(",") if r}


def one_turn(client, headers, text: str, reply: str | None, gemini, fake_speech) -> list[dict]:
    fake_speech.heard.append(text)
    if reply is not None:
        gemini.reply(reply)
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        return until_done(ws)


# --- REQ-BE-140 -----------------------------------------------------------------------------------


def test_nothing_kept_while_off(client, make_user, voice, gemini, fake_speech):
    person, headers = make_user("Uit")
    before = set(voice_data.audio_dir().glob("*.wav")) if voice_data.audio_dir().exists() else set()
    one_turn(client, headers, "", None, gemini, fake_speech)  # nothing heard
    assert turns(person["id"]) == []
    after = set(voice_data.audio_dir().glob("*.wav")) if voice_data.audio_dir().exists() else set()
    assert after == before


def test_problem_turn_kept_while_on(client, make_user, collecting, gemini, fake_speech):
    person, headers = make_user("Aan")
    one_turn(client, headers, "", None, gemini, fake_speech)
    kept = turns(person["id"])
    assert len(kept) == 1 and reasons(kept[0]) == {"nothing_heard"}
    assert (voice_data.audio_dir() / kept[0].audio_file).is_file()


# --- REQ-BE-141 -----------------------------------------------------------------------------------


def test_consent_required(client, admin_headers, voice):
    response = client.put("/api/admin/voice/data", headers=admin_headers, json={"collect_enabled": True})
    assert response.status_code == 400 and "toestemming" in response.json()["detail"]
    data = client.put(
        "/api/admin/voice/data", headers=admin_headers, json={"collect_enabled": True, "consent": True}
    ).json()
    assert data["collect_enabled"] and data["consent_by"] == "Beheerder" and data["consent_at"]
    client.put("/api/admin/voice/data", headers=admin_headers, json={"collect_enabled": False})


def test_collection_settings(client, admin_headers, make_user, voice):
    data = client.get("/api/admin/voice/data", headers=admin_headers).json()
    assert data["retention_days"] == 180 and data["sample_percent"] == 5
    for bad in ({"retention_days": 0}, {"retention_days": 3651}, {"sample_percent": -1}, {"sample_percent": 101}):
        assert client.put("/api/admin/voice/data", headers=admin_headers, json=bad).status_code == 400
    data = client.put(
        "/api/admin/voice/data", headers=admin_headers, json={"retention_days": 30, "sample_percent": 10}
    ).json()
    assert data["retention_days"] == 30 and data["sample_percent"] == 10
    client.put("/api/admin/voice/data", headers=admin_headers, json={"retention_days": 180, "sample_percent": 5})
    _person, headers = make_user("Geen beheerder")
    assert client.get("/api/admin/voice/data", headers=headers).status_code == 403

    page = browser().get("/admin/ai/voice").text
    assert 'id="voice-data-form"' in page and "Alle spraakdata wissen" in page and "alleen op deze server" in page


def test_switch_off_keeps_old_turns(client, admin_headers, make_user, collecting, gemini, fake_speech):
    person, headers = make_user("Daarna uit")
    one_turn(client, headers, "", None, gemini, fake_speech)
    client.put("/api/admin/voice/data", headers=admin_headers, json={"collect_enabled": False})
    one_turn(client, headers, "", None, gemini, fake_speech)
    assert len(turns(person["id"])) == 1


def test_delete_all_voice_data(client, admin_headers, make_user, collecting, gemini, fake_speech):
    person, headers = make_user("Alles weg")
    one_turn(client, headers, "", None, gemini, fake_speech)
    path = voice_data.audio_dir() / turns(person["id"])[0].audio_file
    assert client.delete("/api/admin/voice/data", headers=admin_headers).json()["deleted"] >= 1
    assert turns() == [] and not path.exists()


# --- REQ-BE-142 -----------------------------------------------------------------------------------


def test_reason_nothing_heard(client, make_user, collecting, gemini, fake_speech):
    person, headers = make_user("Stil")
    one_turn(client, headers, "", None, gemini, fake_speech)
    assert reasons(turns(person["id"])[0]) == {"nothing_heard"}


def test_reason_failed(client, make_user, collecting, gemini, fake_speech):
    person, headers = make_user("Mislukt")
    fake_speech.stt_fails = True
    one_turn(client, headers, "Hallo", None, gemini, fake_speech)
    assert reasons(turns(person["id"])[0]) == {"failed"}


def test_reason_not_understood(client, make_user, collecting, gemini, fake_speech):
    person, headers = make_user("Onbegrepen")
    # this turn
    gemini.call("mark_not_understood", which="current", reason="Onduidelijk woord")
    events = one_turn(client, headers, "Wanneer zwemmeles", "Kun je dat anders zeggen?", gemini, fake_speech)
    assert events[-1]["response"]["status"] == "completed"
    kept = turns(person["id"])
    assert reasons(kept[0]) == {"not_understood"} and kept[0].agent_note == "Onduidelijk woord"
    # the instruction while collecting
    assert any("mark_not_understood" in part for part in gemini.requests[0]["system"])

    # the previous turn of the connection, which was not kept by itself
    fake_speech.heard += ["Wat eten we", "Nee, dat bedoel ik niet"]
    gemini.reply("We eten pasta.")
    gemini.call("mark_not_understood", which="previous").reply("Wat bedoelde je dan?")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        until_done(ws)
        say(ws)
        until_done(ws)
    kept = turns(person["id"])
    assert [t.transcript for t in kept] == ["Wanneer zwemmeles", "Wat eten we"]
    assert reasons(kept[1]) == {"not_understood"} and kept[1].answer == "We eten pasta."


def test_reason_repeated(client, make_user, collecting, gemini, fake_speech):
    person, headers = make_user("Herhaald")
    fake_speech.heard += ["Wanneer is zwemles", "Wanneer is de zwemles", "Wat eten we vanavond"]
    gemini.reply("Dat weet ik niet.").reply("Dat weet ik niet.").reply("Pasta.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        for _ in range(3):
            say(ws)
            until_done(ws)
    kept = turns(person["id"])
    assert [t.transcript for t in kept] == ["Wanneer is zwemles"]  # the third is not like the second
    assert reasons(kept[0]) == {"repeated"}


def test_reason_repeated_only_within_a_minute(client, make_user, collecting, gemini, fake_speech, monkeypatch):
    person, headers = make_user("Later herhaald")
    fake_speech.heard += ["Wanneer is zwemles", "Wanneer is zwemles"]
    gemini.reply("Morgen.").reply("Morgen.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        until_done(ws)
        monkeypatch.setattr(voice_session, "REPEAT_SECONDS", -1)
        say(ws)
        until_done(ws)
    assert turns(person["id"]) == []


def test_reason_stopped(client, make_user, collecting, gemini, fake_speech):
    person, headers = make_user("Gestopt")
    fake_speech.heard.append("Vertel een verhaal")
    gemini.reply("Er was eens een kat. Die liep weg.")
    second = threading.Event()
    fake_speech.before_speaking = lambda text: second.wait(5) if text != "Er was eens een kat." else None
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        while ws.receive_json()["type"] != "response.output_audio.delta":
            pass
        ws.send_json({"type": "response.cancel"})
        while ws.receive_json()["type"] != "response.done":
            pass
        second.set()
        fake_speech.before_speaking = None
        fake_speech.heard.append("Hallo")
        gemini.reply("Hoi.")
        say(ws)  # the cancelled turn has finished before the next starts
        until_done(ws)
    assert reasons(turns(person["id"])[0]) == {"stopped"}


def test_sample(client, admin_headers, make_user, collecting, gemini, fake_speech):
    person, headers = make_user("Steekproef")
    one_turn(client, headers, "Hoe laat is het", "Tien uur.", gemini, fake_speech)
    assert turns(person["id"]) == []
    client.put("/api/admin/voice/data", headers=admin_headers, json={"sample_percent": 100})
    one_turn(client, headers, "Hoe laat is het", "Tien uur.", gemini, fake_speech)
    kept = turns(person["id"])
    assert len(kept) == 1 and kept[0].sample and kept[0].reasons == ""


# --- REQ-BE-143 -----------------------------------------------------------------------------------


def test_kept_turn_contents(client, admin_headers, make_user, collecting, gemini, fake_speech):
    person, headers = make_user("Inhoud")
    gemini.call("search_tasks", start_date="2026-12-01", end_date="2026-12-02")
    gemini.call("mark_not_understood", which="current")
    one_turn(client, headers, "Wat moet ik doen", "Weet ik niet.", gemini, fake_speech)
    turn = turns(person["id"])[0]
    assert turn.transcript == "Wat moet ik doen" and turn.answer == "Weet ik niet."
    assert turn.audio_ms == 1000 and turn.device_name and turn.person_id == person["id"]
    names = [c["name"] for c in json.loads(turn.tool_calls)]
    assert names == ["search_tasks", "mark_not_understood"]
    audio = (voice_data.audio_dir() / turn.audio_file).read_bytes()
    assert audio[:4] == b"RIFF" and audio[44:] == SECOND


def test_audio_not_in_ai_log(client, admin_headers, make_user, collecting, gemini, fake_speech):
    person, headers = make_user("Niet in log")
    client.put("/api/admin/ai/config", headers=admin_headers, json={"debug_log_enabled": True})
    try:
        one_turn(client, headers, "", None, gemini, fake_speech)
    finally:
        client.put("/api/admin/ai/config", headers=admin_headers, json={"debug_log_enabled": False})
    turn = turns(person["id"])[0]
    db = SessionLocal()
    try:
        for call in db.query(AiCall).filter(AiCall.person_id == person["id"]):
            for body in (call.request_body or "", call.response_body or ""):
                assert turn.audio_file not in body and "RIFF" not in body
    finally:
        db.close()


# --- REQ-BE-144 -----------------------------------------------------------------------------------


def test_training_right(client, admin_headers, make_user):
    person, headers = make_user("Recht")
    assert client.get("/api/ai-training/turns", headers=headers).status_code == 403
    assert client.get("/api/ai-training/turns", headers=admin_headers).status_code == 403  # admin alone is not enough
    assert (
        client.put(
            f"/api/admin/users/{person['id']}/ai-training", headers=headers, json={"can_train_ai": True}
        ).status_code
        == 403
    )
    me = client.get("/api/me", headers=admin_headers).json()
    client.put(f"/api/admin/users/{me['id']}/ai-training", headers=admin_headers, json={"can_train_ai": True})
    try:
        assert client.get("/api/ai-training/turns", headers=admin_headers).status_code == 200
    finally:
        client.put(f"/api/admin/users/{me['id']}/ai-training", headers=admin_headers, json={"can_train_ai": False})
    client.put(f"/api/admin/users/{person['id']}/ai-training", headers=admin_headers, json={"can_train_ai": True})
    assert client.get("/api/ai-training/turns", headers=headers).status_code == 200
    assert client.get(f"/api/admin/users/{person['id']}/ai-training", headers=admin_headers).json() == {
        "can_train_ai": True
    }
    page = browser().get(f"/admin/user/{person['id']}").text
    assert 'data-tab="ai-training">AI trainen' in page and 'id="can-train-ai"' in page


# --- REQ-BE-145 -----------------------------------------------------------------------------------


def test_menu_item(client, admin_headers, make_user):
    person, headers = make_user("Menu")
    assert client.get("/api/me", headers=headers).json()["can_train_ai"] is False
    client.put(f"/api/admin/users/{person['id']}/ai-training", headers=admin_headers, json={"can_train_ai": True})
    assert client.get("/api/me", headers=headers).json()["can_train_ai"] is True
    page = browser().get("/profile").text
    profile, item, admin = (
        page.index('href="/profile"'),
        page.index('href="/ai-training"'),
        page.index('id="admin-link"'),
    )
    assert profile < item < admin < page.index('href="/logout"')


def test_turn_tabs(client, make_user, collecting, trainer, gemini, fake_speech):
    _person, headers = make_user("Tabs")
    one_turn(client, headers, "", None, gemini, fake_speech)
    one_turn(client, headers, "Eerste", "Hm.", gemini, fake_speech)  # not kept
    gemini.call("mark_not_understood", which="current")
    one_turn(client, headers, "Tweede", "Hm.", gemini, fake_speech)
    todo = client.get("/api/ai-training/turns?tab=todo", headers=trainer).json()
    assert [t["transcript"] for t in todo][:2] == ["Tweede", ""]  # newest first
    first = todo[0]
    assert first["has_audio"] and first["device"] and first["created_at"]
    assert first["reasons"] == [{"id": "not_understood", "label": "Niet begrepen"}]
    assert client.get("/api/ai-training/turns?tab=done", headers=trainer).json() == []
    audio = client.get(f"/api/ai-training/turns/{first['id']}/audio", headers=trainer)
    assert audio.status_code == 200 and audio.headers["content-type"] == "audio/wav"


def test_process_turn(client, make_user, collecting, trainer, gemini, fake_speech):
    _person, headers = make_user("Verwerken")
    one_turn(client, headers, "", None, gemini, fake_speech)
    turn = client.get("/api/ai-training/turns", headers=trainer).json()[0]
    saved = client.put(
        f"/api/ai-training/turns/{turn['id']}",
        headers=trainer,
        json={"corrected_text": "wanneer zwemles", "meaning": ""},
    ).json()
    assert saved["status"] == "processed" and saved["corrected_text"] == "wanneer zwemles" and saved["meaning"] == ""
    assert saved["processed_by"].startswith("Trainer") and saved["processed_at"]
    assert turn["id"] not in [t["id"] for t in client.get("/api/ai-training/turns", headers=trainer).json()]
    done = client.get("/api/ai-training/turns?tab=done", headers=trainer).json()
    assert turn["id"] in [t["id"] for t in done]
    again = client.put(
        f"/api/ai-training/turns/{turn['id']}", headers=trainer, json={"corrected_text": "", "meaning": "Zwemles?"}
    ).json()
    assert again["meaning"] == "Zwemles?" and again["corrected_text"] == ""


def test_delete_turn_needs_reason(client, make_user, collecting, trainer, gemini, fake_speech):
    _person, headers = make_user("Weg")
    one_turn(client, headers, "", None, gemini, fake_speech)
    one_turn(client, headers, "", None, gemini, fake_speech)
    wrong, irrelevant = client.get("/api/ai-training/turns", headers=trainer).json()[:2]
    assert client.post(f"/api/ai-training/turns/{wrong['id']}/delete", headers=trainer, json={}).status_code == 400

    assert (
        client.post(
            f"/api/ai-training/turns/{wrong['id']}/delete", headers=trainer, json={"reason": "wrong_call"}
        ).status_code
        == 200
    )
    done = {t["id"]: t for t in client.get("/api/ai-training/turns?tab=done", headers=trainer).json()}
    assert done[wrong["id"]]["status"] == "wrong_call" and done[wrong["id"]]["has_audio"]

    path = voice_data.audio_dir() / next(t for t in turns() if t.id == irrelevant["id"]).audio_file
    client.post(f"/api/ai-training/turns/{irrelevant['id']}/delete", headers=trainer, json={"reason": "not_relevant"})
    assert irrelevant["id"] not in [t.id for t in turns()] and not path.exists()


def test_training_page(client, admin_headers, trainer):
    web = browser()
    assert web.get("/ai-training").status_code == 303  # the admin has no right
    me = client.get("/api/me", headers=admin_headers).json()
    client.put(f"/api/admin/users/{me['id']}/ai-training", headers=admin_headers, json={"can_train_ai": True})
    try:
        page = web.get("/ai-training")
        assert page.status_code == 200
        for label in ("AI trainen", "Te verwerken", "Verwerkt", "ai_training.js"):
            assert label in page.text
    finally:
        client.put(f"/api/admin/users/{me['id']}/ai-training", headers=admin_headers, json={"can_train_ai": False})


# --- REQ-BE-146 -----------------------------------------------------------------------------------


def test_retention(client, make_user, collecting, trainer, gemini, fake_speech):
    _person, headers = make_user("Termijn")
    one_turn(client, headers, "", None, gemini, fake_speech)
    one_turn(client, headers, "", None, gemini, fake_speech)
    old_open, old_done = client.get("/api/ai-training/turns", headers=trainer).json()[:2]
    client.put(f"/api/ai-training/turns/{old_done['id']}", headers=trainer, json={"meaning": "Iets"})
    files = {t.id: voice_data.audio_dir() / t.audio_file for t in turns()}
    db = SessionLocal()
    try:
        assert voice_data.purge_expired(db, now=voice_data._now() + timedelta(days=179)) == 0
        voice_data.purge_expired(db, now=voice_data._now() + timedelta(days=181))
    finally:
        db.close()
    left = {t.id: t for t in turns()}
    assert old_open["id"] not in left and not files[old_open["id"]].exists()
    assert left[old_done["id"]].audio_file is None and left[old_done["id"]].meaning == "Iets"
    assert not files[old_done["id"]].exists()


# --- REQ-BE-147, 148 ------------------------------------------------------------------------------


def processed(client, trainer, headers, gemini, fake_speech, heard: str, corrected: str, meaning: str) -> int:
    """A turn the AI buddy did not understand, then saved on the page 'AI trainen'; returns its id."""
    gemini.call("mark_not_understood", which="current")
    one_turn(client, headers, heard, "Hm.", gemini, fake_speech)
    turn = client.get("/api/ai-training/turns", headers=trainer).json()[0]
    client.put(
        f"/api/ai-training/turns/{turn['id']}",
        headers=trainer,
        json={"corrected_text": corrected, "meaning": meaning},
    )
    return turn["id"]


def test_intents_from_processed_turns(client, make_user, collecting, trainer, gemini, fake_speech):
    _person, headers = make_user("Intents")
    with_meaning = processed(
        client, trainer, headers, gemini, fake_speech, "wanneer zwemmeles", "", "Wanneer is de zwemles?"
    )
    without = processed(client, trainer, headers, gemini, fake_speech, "ko ko", "koekje", "")
    gemini.call("mark_not_understood", which="current")
    one_turn(client, headers, "per ongeluk", "Hm.", gemini, fake_speech)
    wrong = client.get("/api/ai-training/turns", headers=trainer).json()[0]
    client.put(f"/api/ai-training/turns/{wrong['id']}", headers=trainer, json={"meaning": "Niets"})
    client.post(f"/api/ai-training/turns/{wrong['id']}/delete", headers=trainer, json={"reason": "wrong_call"})
    db = SessionLocal()
    try:
        ids = [t.id for t in voice_data.intents(db)]
    finally:
        db.close()
    assert with_meaning in ids and without not in ids and wrong["id"] not in ids


def test_intents_given(client, make_user, collecting, trainer, gemini, fake_speech):
    _person, headers = make_user("Gegeven")
    processed(
        client, trainer, headers, gemini, fake_speech, "wanneer zwemmeles", "wanneer zwemles", "Wanneer is de zwemles?"
    )
    # by voice
    one_turn(client, headers, "Hallo", "Hoi.", gemini, fake_speech)
    system = gemini.requests[-1]["system"]
    part = next(p for p in system if p.startswith(voice_data.INTENTS_HEADER))
    assert system.index(part) > 0  # after the AI buddy's own rules
    assert (
        'Verstaan: "wanneer zwemmeles"; eigenlijk gezegd: "wanneer zwemles"; bedoeling: "Wanneer is de zwemles?"'
        in part
    )
    # in chat
    client.post("/api/ai/messages", headers=headers, json={"text": "Hallo"})
    assert any(p.startswith(voice_data.INTENTS_HEADER) for p in gemini.requests[-1]["system"])


def test_intents_limit(client, make_user, collecting, trainer, gemini, fake_speech, monkeypatch):
    _person, headers = make_user("Limiet")
    first = processed(client, trainer, headers, gemini, fake_speech, "eerste", "", "Een")
    second = processed(client, trainer, headers, gemini, fake_speech, "tweede", "", "Twee")
    monkeypatch.setattr(voice_data, "MAX_INTENTS", 1)
    db = SessionLocal()
    try:
        text, ids = voice_data.intents_prompt(db)
        assert ids == [second] and first not in ids
    finally:
        db.close()


def test_intents_recorded(client, admin_headers, make_user, collecting, trainer, gemini, fake_speech, monkeypatch):
    person, headers = make_user("Vastgelegd")
    intent = processed(client, trainer, headers, gemini, fake_speech, "zwemmeles", "", "Zwemles")
    # with a kept turn
    gemini.call("mark_not_understood", which="current")
    one_turn(client, headers, "Iets anders", "Hm.", gemini, fake_speech)
    assert intent in json.loads(turns(person["id"])[-1].intent_ids)

    # with the AI call: the call context carries them, and the log stores them
    seen = []

    def generate(cfg, system, contents, *, allow_tools, log=None, extra_tools=None):
        seen.append(log)
        return {"role": "model", "parts": [{"text": "Hoi."}]}

    monkeypatch.setattr(ai_buddy, "generate", generate)
    client.post("/api/ai/messages", headers=headers, json={"text": "Hallo"})
    assert intent in seen[-1].intent_ids
    db = SessionLocal()
    try:
        cfg = ai_buddy.get_config(db)
        ai_monitoring.record_call(
            seen[-1],
            cfg,
            request_body={},
            duration_ms=1,
            status="ok",
            http_status=200,
            error_message=None,
            usage={},
            response_text="Hoi.",
        )
        call = db.query(AiCall).filter(AiCall.person_id == person["id"]).order_by(AiCall.id.desc()).first()
        assert intent in json.loads(call.intent_ids)
    finally:
        db.close()
