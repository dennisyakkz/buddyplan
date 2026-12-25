"""REQ-BE-120 .. 130: the voice assistant. Gemini and the speech services are fakes; the tools run for real.

A test client plays the device: it speaks the Realtime subset over the WebSocket, as the Echo Show does.
"""

import base64
import threading
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.database import SessionLocal
from app.main import app
from app.models import AgendaItem, AiCall, VoiceToken
from app.services import ai_buddy
from app.services.voice import session as voice_session
from app.services.voice import speech
from tests.conftest import ADMIN_PASSWORD, ADMIN_USERNAME
from tests.test_ai_buddy import FakeGemini

DAY = (datetime.now(UTC) + timedelta(days=3)).date()
SECOND = b"\x01\x00" * speech.SAMPLE_RATE  # one second of 24 kHz audio


class FakeSpeech:
    """Speech to text gives the next scripted text; text to speech gives 0.1 s of audio per character."""

    model_stt, model_tts = "fake-stt", "fake-tts"

    def __init__(self, monkeypatch):
        self.heard: list[str] = []
        self.spoken: list[tuple[str, str, str]] = []
        self.audio: list[bytes] = []
        self.stt_fails = False
        self.tts_fails = False
        self.before_speaking = None  # called with the text, in the worker thread
        stt, tts = self._Stt(self), self._Tts(self)
        monkeypatch.setattr(speech, "make_stt", lambda cfg: stt)
        monkeypatch.setattr(speech, "make_tts", lambda cfg: tts)

    class _Stt:
        model = "fake-stt"

        def __init__(self, outer):
            self.outer = outer

        def transcribe(self, pcm, language):
            self.outer.audio.append(pcm)
            if self.outer.stt_fails:
                raise RuntimeError("stt down")
            return self.outer.heard.pop(0) if self.outer.heard else ""

    class _Tts:
        model = "fake-tts"

        def __init__(self, outer):
            self.outer = outer

        def synthesize(self, text, language, voice):
            if self.outer.before_speaking:
                self.outer.before_speaking(text)
            if self.outer.tts_fails:
                raise RuntimeError("tts down")
            self.outer.spoken.append((text, language, voice))
            return b"\x00\x00" * 2400 * len(text)


@pytest.fixture
def voice(client, admin_headers):
    """The AI buddy and voice switched on."""
    ai = client.put(
        "/api/admin/ai/config",
        headers=admin_headers,
        json={"api_key": "AIza-test-key-1234", "model": "gemini-test", "system_prompt": "", "enabled": True},
    )
    assert ai.status_code == 200, ai.text
    response = client.put(
        "/api/admin/voice/config",
        headers=admin_headers,
        json={
            "enabled": True,
            "stt_key": "stt-key-5678",
            "stt_region": "westeurope",
            "tts_key": "tts-key-9012",
            "tts_region": "westeurope",
            "language": "nl-NL",
            "voice": "nl-NL-FennaNeural",
        },
    )
    assert response.status_code == 200, response.text
    yield
    client.put("/api/admin/voice/config", headers=admin_headers, json={"enabled": False})
    client.put("/api/admin/ai/config", headers=admin_headers, json={"enabled": False})


@pytest.fixture
def gemini(monkeypatch):
    return FakeGemini(monkeypatch)


@pytest.fixture
def fake_speech(monkeypatch):
    return FakeSpeech(monkeypatch)


def voice_token(client, headers) -> str:
    response = client.post("/api/app/voice-token", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["token"]


def connect(client, token):
    return client.websocket_connect("/api/voice/realtime", headers={"Authorization": f"Bearer {token}"})


def say(ws, seconds: float = 1.0) -> None:
    """The device sends what was said and asks for the answer."""
    audio = SECOND * int(seconds) + SECOND[: int((seconds % 1) * len(SECOND)) // 2 * 2]
    ws.send_json({"type": "input_audio_buffer.append", "audio": base64.b64encode(audio).decode()})
    ws.send_json({"type": "input_audio_buffer.commit"})
    ws.send_json({"type": "response.create"})


def until_done(ws) -> list[dict]:
    """Events up to and including response.done."""
    events = []
    while True:
        event = ws.receive_json()
        events.append(event)
        if event["type"] == "response.done":
            return events


def types(events) -> list[str]:
    return [e["type"] for e in events]


def opened(ws) -> dict:
    first = ws.receive_json()
    assert first["type"] == "session.created"
    return first


def agenda_titles(person_id: int) -> set[str]:
    db = SessionLocal()
    try:
        return {i.title for i in db.query(AgendaItem).filter(AgendaItem.person_id == person_id)}
    finally:
        db.close()


# --- REQ-BE-120: one agent for chat and voice ---------------------------------------------------


def test_voice_turn_uses_the_agent_tools(client, make_user, voice, gemini, fake_speech):
    person, headers = make_user("Spraak")
    fake_speech.heard.append("Zet zwemles in mijn agenda")
    gemini.call("create_agenda_item", person_id=person["id"], title="Zwemles", date=DAY.isoformat())
    gemini.reply("Ik heb zwemles in je agenda gezet.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        events = until_done(ws)
    assert events[-1]["response"]["status"] == "completed"
    assert "Zwemles" in agenda_titles(person["id"])
    assert gemini.tool_results()[0]["created"]["title"] == "Zwemles"


def test_voice_turn_has_the_users_rights(client, make_user, voice, gemini, fake_speech):
    other, _ = make_user("Ander")
    _person, headers = make_user("Zonder rechten")
    fake_speech.heard.append("Zet iets bij de ander")
    gemini.call("create_agenda_item", person_id=other["id"], title="Mag niet", date=DAY.isoformat())
    gemini.reply("Dat mag ik niet.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        until_done(ws)
    assert "error" in gemini.tool_results()[0]
    assert "Mag niet" not in agenda_titles(other["id"])


# --- REQ-BE-121: settings -------------------------------------------------------------------------


def test_voice_settings(client, admin_headers, voice):
    data = client.get("/api/admin/voice/config", headers=admin_headers).json()
    assert data["enabled"] and data["available"]
    assert data["stt_key_hint"].endswith("5678") and "stt-key" not in data["stt_key_hint"]
    assert data["tts_key_hint"].endswith("9012")
    assert data["stt_region"] == "westeurope" and data["voice"] == "nl-NL-FennaNeural"
    # an empty key keeps the stored one
    client.put("/api/admin/voice/config", headers=admin_headers, json={"stt_key": "", "voice": "nl-NL-MaartenNeural"})
    data = client.get("/api/admin/voice/config", headers=admin_headers).json()
    assert data["has_stt_key"] and data["voice"] == "nl-NL-MaartenNeural"
    assert client.put("/api/admin/voice/config", headers=admin_headers, json={"stt_provider": "x"}).status_code == 400

    web = browser()
    page = web.get("/admin/ai/voice")
    assert page.status_code == 200
    assert 'id="voice-config-form"' in page.text and "Microsoft" in page.text and "admin_voice" in page.text
    assert 'href="/admin/ai/voice" class="active">Voice assistant' in page.text
    # the AI buddy's own settings page no longer has the voice part
    assert 'id="voice-config-form"' not in web.get("/admin/ai").text


def browser() -> TestClient:
    """A separate client with an admin web session, so its cookie stays out of the shared client."""
    web = TestClient(app, follow_redirects=False)
    web.post("/login", data={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD})
    return web


def test_voice_unavailable_until_configured(client, admin_headers, make_user, voice):
    _person, headers = make_user("Uit")
    assert client.post("/api/app/voice-token", headers=headers).status_code == 200
    client.put("/api/admin/voice/config", headers=admin_headers, json={"enabled": False})
    response = client.post("/api/app/voice-token", headers=headers)
    assert response.status_code == 503 and response.json()["detail"] == "De spraakassistent is niet beschikbaar."
    client.put("/api/admin/voice/config", headers=admin_headers, json={"enabled": True, "clear_tts_key": True})
    assert client.post("/api/app/voice-token", headers=headers).status_code == 503
    client.put("/api/admin/voice/config", headers=admin_headers, json={"tts_key": "tts-key-9012"})
    client.put("/api/admin/ai/config", headers=admin_headers, json={"enabled": False})
    assert client.post("/api/app/voice-token", headers=headers).status_code == 503  # the AI buddy is off


# --- REQ-BE-123: voice tokens ---------------------------------------------------------------------


def test_voice_token(client, make_user, voice):
    _person, headers = make_user("Token")
    response = client.post("/api/app/voice-token", headers=headers)
    data = response.json()
    assert data["url"] == "ws://testserver/api/voice/realtime"
    behind_proxy = client.post("/api/app/voice-token", headers={**headers, "X-Forwarded-Proto": "https"})
    assert behind_proxy.json()["url"].startswith("wss://")
    expires = datetime.fromisoformat(data["expires_at"])
    assert timedelta(minutes=59) < expires - datetime.now(UTC) <= timedelta(hours=1)
    db = SessionLocal()
    try:
        hashes = [t.token_hash for t in db.query(VoiceToken)]
        assert data["token"] not in hashes and all(len(h) == 64 for h in hashes)
    finally:
        db.close()


def test_voice_token_only_for_voice(client, make_user, voice):
    _person, headers = make_user("Alleen spraak")
    token = voice_token(client, headers)
    assert client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    # a web session is not a device
    assert browser().post("/api/app/voice-token").status_code == 403


def refused(client, token) -> tuple[int, str]:
    with connect(client, token) as ws:
        error = ws.receive_json()
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    return closed.value.code, error["error"]["code"]


def test_voice_token_revoked(client, admin_headers, make_user, voice, monkeypatch):
    person, headers = make_user("Ingetrokken")
    token = voice_token(client, headers)
    devices = client.get("/api/me/devices", headers=headers).json()
    client.delete(f"/api/me/devices/{devices[0]['device_id']}", headers=headers)
    assert refused(client, token) == (4401, "invalid_token")

    person, headers = make_user("Verlopen")
    token = voice_token(client, headers)
    monkeypatch.setattr(
        "app.services.voice.tokens._now", lambda: datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=2)
    )
    assert refused(client, token) == (4401, "invalid_token")
    monkeypatch.undo()

    person, headers = make_user("Verwijderd")
    token = voice_token(client, headers)
    client.delete(f"/api/admin/users/{person['id']}", headers=admin_headers)
    assert refused(client, token) == (4401, "invalid_token")


# --- REQ-BE-124: the protocol ---------------------------------------------------------------------


def test_voice_handshake(client, admin_headers, make_user, voice):
    assert refused(client, "geen-token") == (4401, "invalid_token")
    _person, headers = make_user("Handdruk")
    token = voice_token(client, headers)
    client.put("/api/admin/voice/config", headers=admin_headers, json={"enabled": False})
    assert refused(client, token) == (4503, "voice_unavailable")


def test_voice_turn_events(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Beurt")
    fake_speech.heard.append("Hoe laat is het")
    gemini.reply("Het is tien uur.")
    with connect(client, voice_token(client, headers)) as ws:
        created = opened(ws)
        assert created["session"]["audio"]["input"]["format"] == {"type": "audio/pcm", "rate": 24000}
        say(ws)
        events = until_done(ws)
    assert types(events)[:3] == [
        "input_audio_buffer.committed",
        "response.created",
        "conversation.item.input_audio_transcription.completed",
    ]
    assert events[2]["transcript"] == "Hoe laat is het"
    assert types(events)[3] == "response.output_audio_transcript.delta"
    assert "response.output_audio.delta" in types(events)
    assert types(events)[-3:] == [
        "response.output_audio_transcript.done",
        "response.output_audio.done",
        "response.done",
    ]
    assert events[-3]["transcript"] == "Het is tien uur."
    assert events[-1]["response"]["status"] == "completed"
    audio = b"".join(base64.b64decode(e["delta"]) for e in events if e["type"] == "response.output_audio.delta")
    assert len(audio) == 2 * 2400 * len("Het is tien uur.")
    assert fake_speech.audio[0] == SECOND  # the committed audio, as sent


def test_voice_unknown_event(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Onbekend")
    fake_speech.heard.append("Hallo")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        ws.send_json({"type": "something.else", "event_id": "e1"})
        error = ws.receive_json()
        assert error["type"] == "error" and error["error"]["code"] == "unknown_event"
        assert error["error"]["event_id"] == "e1"
        say(ws)  # still open
        assert until_done(ws)[-1]["response"]["status"] == "completed"


def test_voice_two_turns(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Twee")
    fake_speech.heard += ["Eerste vraag", "Tweede vraag"]
    gemini.reply("Eerste antwoord.").reply("Tweede antwoord.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        assert until_done(ws)[-1]["response"]["status"] == "completed"
        say(ws)
        events = until_done(ws)
    assert events[-3]["transcript"] == "Tweede antwoord."
    # the second turn has the first as context (REQ-BE-126)
    texts = [p["text"] for c in gemini.requests[-1]["contents"] for p in c["parts"]]
    assert texts == ["Eerste vraag", "Eerste antwoord.", "Tweede vraag"]


# --- REQ-BE-125: a turn ---------------------------------------------------------------------------


def test_voice_audio_starts_after_first_sentence(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Zinnen")
    fake_speech.heard.append("Wat staat er morgen")
    gemini.reply("Morgen heb je zwemles. Daarna komt oma.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        events = until_done(ws)
    sequence = [
        (e["type"], e.get("delta", "")[:20])
        for e in events
        if e["type"] in ("response.output_audio_transcript.delta", "response.output_audio.delta")
    ]
    first_audio = next(i for i, (t, _) in enumerate(sequence) if t == "response.output_audio.delta")
    second_sentence = next(i for i, (t, d) in enumerate(sequence) if t.endswith("transcript.delta") and "oma" in d)
    assert first_audio < second_sentence
    assert [s[0] for s in fake_speech.spoken] == ["Morgen heb je zwemles.", "Daarna komt oma."]


def test_voice_nothing_heard(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Stil")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        events = until_done(ws)
    assert events[-3]["transcript"] == "Sorry, dat verstond ik niet."
    assert events[-1]["response"]["status"] == "completed"
    assert gemini.requests == []


def test_voice_agent_fails(client, make_user, voice, fake_speech, monkeypatch):
    _person, headers = make_user("Storing")
    fake_speech.heard.append("Hallo")

    def down(*_args, **_kwargs):
        raise ai_buddy.AiUnavailable("503: overloaded")

    monkeypatch.setattr(ai_buddy, "generate", down)
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        events = until_done(ws)
    assert events[-1]["response"]["status"] == "failed"
    assert any(e["type"] == "error" and e["error"]["code"] == "agent_failed" for e in events)
    spoken = [e["transcript"] for e in events if e["type"] == "response.output_audio_transcript.done"]
    assert spoken == ["De AI buddy is nu niet bereikbaar. Probeer het later opnieuw."]


def test_voice_speech_to_text_fails(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Geen stt")
    fake_speech.stt_fails = True
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        events = until_done(ws)
    assert events[-1]["response"]["status"] == "failed"
    assert any(e["type"] == "error" and e["error"]["code"] == "speech_to_text_failed" for e in events)


# --- REQ-BE-126: memory ---------------------------------------------------------------------------


def add_item(person_id: int, title: str) -> int:
    db = SessionLocal()
    try:
        item = AgendaItem(person_id=person_id, title=title, source="manual", repeat_type="once", anchor_date=DAY)
        db.add(item)
        db.commit()
        return item.id
    finally:
        db.close()


def test_voice_confirm_in_session(client, make_user, voice, gemini, fake_speech):
    person, headers = make_user("Wissen")
    item = add_item(person["id"], "Tandarts")
    fake_speech.heard += ["Haal de tandarts weg", "ja"]
    gemini.call("delete_agenda_item", id=item).reply("Zal ik de tandarts verwijderen?")
    gemini.call("delete_agenda_item", id=item, confirmed=True).reply("Verwijderd.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        until_done(ws)
        assert "Tandarts" in agenda_titles(person["id"])  # not without a 'ja'
        say(ws)
        until_done(ws)
    assert "Tandarts" not in agenda_titles(person["id"])

    # a confirmation on a new connection does not count
    item = add_item(person["id"], "Kapper")
    fake_speech.heard += ["Haal de kapper weg", "ja"]
    gemini.call("delete_agenda_item", id=item).reply("Zal ik de kapper verwijderen?")
    gemini.call("delete_agenda_item", id=item, confirmed=True).reply("Verwijderd.")
    token = voice_token(client, headers)
    for _ in range(2):
        with connect(client, token) as ws:
            opened(ws)
            say(ws)
            until_done(ws)
    assert "Kapper" in agenda_titles(person["id"])


def test_voice_not_in_chat_history(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Geen chat")
    fake_speech.heard.append("Hallo")
    gemini.reply("Hoi.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        until_done(ws)
    assert client.get("/api/ai/messages", headers=headers).json() == []


# --- REQ-BE-127: device tools and instructions ----------------------------------------------------

TIMER = {
    "type": "function",
    "name": "device_timer_start",
    "description": "Start een timer",
    "parameters": {"type": "object", "properties": {"seconds": {"type": "integer"}}, "required": ["seconds"]},
}


def test_voice_device_tool(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Timer")
    fake_speech.heard.append("Zet een timer van vijf minuten")
    gemini.call("device_timer_start", seconds=300).reply("De timer loopt.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        ws.send_json({"type": "session.update", "session": {"tools": [TIMER]}})
        assert ws.receive_json()["type"] == "session.updated"
        say(ws)
        events = until_done(ws)
        call = events[-2]["item"]
        assert events[-2]["type"] == "response.output_item.done" and call["type"] == "function_call"
        assert call["name"] == "device_timer_start" and call["arguments"] == '{"seconds": 300}'
        assert events[-1]["response"]["status"] == "completed"
        output = {"type": "function_call_output", "call_id": call["call_id"], "output": '{"ok": true}'}
        ws.send_json({"type": "conversation.item.create", "item": output})
        assert ws.receive_json()["type"] == "conversation.item.created"
        ws.send_json({"type": "response.create"})
        events = until_done(ws)
    assert events[0]["type"] == "response.created"
    assert events[-3]["transcript"] == "De timer loopt."
    assert gemini.tool_results() == [{"ok": True}]
    declared = gemini.requests[0]
    assert declared["allow_tools"]


def test_voice_device_tool_name_clash(client, make_user, voice, gemini, fake_speech, monkeypatch):
    _person, headers = make_user("Gedeclareerd")
    seen = {}

    def generate(cfg, system, contents, *, allow_tools, log=None, extra_tools=None):
        seen["tools"] = extra_tools
        return {"role": "model", "parts": [{"text": "Goed."}]}

    monkeypatch.setattr(ai_buddy, "generate", generate)
    fake_speech.heard.append("Hallo")
    clash = {"type": "function", "name": "create_task", "description": "niet van het apparaat"}
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        ws.send_json({"type": "session.update", "session": {"tools": [TIMER, clash]}})
        updated = ws.receive_json()
        say(ws)
        until_done(ws)
    assert [t["name"] for t in updated["session"]["tools"]] == ["device_timer_start"]  # the clash is ignored
    assert seen["tools"] == [
        voice_session.STEP_TOOL_DECLARATION,  # the backend's own voice tool for task guidance (REQ-ECH-071)
        {"name": "device_timer_start", "description": "Start een timer", "parametersJsonSchema": TIMER["parameters"]},
    ]


def test_voice_device_tool_limit(client, make_user, voice, gemini, fake_speech, monkeypatch):
    _person, headers = make_user("Limiet")
    monkeypatch.setattr(ai_buddy, "MAX_TOOL_CALLS", 1)
    fake_speech.heard.append("Twee timers")
    gemini.call("search_tasks", start_date=DAY.isoformat(), end_date=DAY.isoformat())
    gemini.call("device_timer_start", seconds=60).reply("Klaar.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        ws.send_json({"type": "session.update", "session": {"tools": [TIMER]}})
        ws.receive_json()
        say(ws)
        events = until_done(ws)
    # the device tool came after the limit, so it never reached the device
    assert not any(e["type"] == "response.output_item.done" for e in events)
    assert gemini.requests[-1]["allow_tools"] is False


def test_voice_device_instructions(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Instructies")
    fake_speech.heard.append("Hallo")
    gemini.reply("Hoi.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        ws.send_json({"type": "session.update", "session": {"instructions": "Je staat in de keuken. " + "x" * 5000}})
        ws.receive_json()
        say(ws)
        until_done(ws)
    system = gemini.requests[0]["system"]
    assert system[0] == ai_buddy.DEFAULT_SYSTEM_PROMPT  # the agent's own rules first
    device = system[-1]
    assert device.startswith(voice_session.DEVICE_INSTRUCTIONS_HEADER)
    assert "Je staat in de keuken." in device
    assert len(device) - len(voice_session.DEVICE_INSTRUCTIONS_HEADER) - 2 == 4000


# --- REQ-BE-128: spoken answers -------------------------------------------------------------------


def test_voice_prompt(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Prompt")
    fake_speech.heard.append("Hallo")
    gemini.reply("Hoi.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        until_done(ws)
    assert voice_session.VOICE_PROMPT in gemini.requests[0]["system"]
    client.post("/api/ai/messages", headers=headers, json={"text": "Hallo"})
    assert voice_session.VOICE_PROMPT not in gemini.requests[-1]["system"]


def test_voice_language_from_admin(client, admin_headers, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Taal")
    client.put("/api/admin/voice/config", headers=admin_headers, json={"voice": "nl-NL-MaartenNeural"})
    fake_speech.heard.append("Hallo")
    gemini.reply("Hoi.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        ws.send_json({"type": "session.update", "session": {"language": "en-US"}})
        ws.receive_json()
        say(ws)
        until_done(ws)
    assert fake_speech.spoken == [("Hoi.", "nl-NL", "nl-NL-MaartenNeural")]


# --- REQ-BE-129: stopping, limits, no stored audio ------------------------------------------------


def test_voice_cancel(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Stop")
    fake_speech.heard.append("Vertel een verhaal")
    gemini.reply("Er was eens een kat. Die liep weg. Het einde.")
    second = threading.Event()
    fake_speech.before_speaking = lambda text: second.wait(5) if text != "Er was eens een kat." else None
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        while ws.receive_json()["type"] != "response.output_audio.delta":
            pass
        ws.send_json({"type": "response.cancel"})
        events = []
        while True:
            event = ws.receive_json()
            if event["type"] == "response.done":
                break
            events.append(event)
        second.set()
        assert event["response"]["status"] == "cancelled"
        # the connection goes on, and nothing more of the cancelled answer arrives
        fake_speech.before_speaking = None
        fake_speech.heard.append("Hallo")
        gemini.reply("Hoi.")
        say(ws)
        after = until_done(ws)
    assert not any("liep weg" in e.get("delta", "") for e in events + after)
    assert after[-1]["response"]["status"] == "completed"


def test_voice_turn_too_long(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Lang")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        audio = base64.b64encode(SECOND * 31).decode()
        ws.send_json({"type": "input_audio_buffer.append", "audio": audio})
        assert ws.receive_json()["error"]["code"] == "turn_too_long"
        ws.send_json({"type": "input_audio_buffer.commit"})
        assert ws.receive_json()["error"]["code"] == "turn_too_long"
        ws.send_json({"type": "response.create"})
        assert ws.receive_json()["error"]["code"] == "no_audio"
    assert fake_speech.audio == []


def test_voice_idle_close(client, make_user, voice, monkeypatch):
    _person, headers = make_user("Stilte")
    monkeypatch.setattr(voice_session, "IDLE_SECONDS", 0.2)
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == 1000


def test_voice_no_audio_stored(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Geen opslag")
    fake_speech.heard.append("Hallo")
    gemini.reply("Hoi.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        until_done(ws)
    marker = base64.b64encode(SECOND[:300]).decode()
    db = SessionLocal()
    try:
        for call in db.query(AiCall):
            for body in (call.request_body, call.response_body):
                assert not body or marker not in body
    finally:
        db.close()


# --- REQ-BE-130: log and costs --------------------------------------------------------------------


def test_voice_calls_logged(client, admin_headers, make_user, voice, gemini, fake_speech):
    person, headers = make_user("Log")
    fake_speech.heard.append("Hallo daar")
    gemini.reply("Hoi.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws, 1.5)
        until_done(ws)
    db = SessionLocal()
    try:
        calls = {c.activity: c for c in db.query(AiCall).filter(AiCall.person_id == person["id"])}
    finally:
        db.close()
    assert calls["voice_stt"].model == "fake-stt" and calls["voice_stt"].audio_ms == 1500
    assert calls["voice_stt"].status == "ok" and calls["voice_stt"].response_body is None  # no debug log
    assert calls["voice_tts"].characters == len("Hoi.")

    client.put("/api/admin/ai/config", headers=admin_headers, json={"debug_log_enabled": True})
    try:
        fake_speech.heard.append("Nog een keer")
        gemini.reply("Goed.")
        with connect(client, voice_token(client, headers)) as ws:
            opened(ws)
            say(ws)
            until_done(ws)
        db = SessionLocal()
        try:
            stt = (
                db.query(AiCall)
                .filter(AiCall.person_id == person["id"], AiCall.activity == "voice_stt")
                .order_by(AiCall.id.desc())
                .first()
            )
            assert stt.response_body == "Nog een keer"
        finally:
            db.close()
    finally:
        client.put("/api/admin/ai/config", headers=admin_headers, json={"debug_log_enabled": False})


def test_voice_costs(client, admin_headers, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Kosten")
    for model, price in (("fake-stt", 2.0), ("fake-tts", 16.0)):
        response = client.post(
            "/api/admin/ai/prices",
            headers=admin_headers,
            json={"model": model, "input_price_per_1m": price, "output_price_per_1m": 0, "valid_from": "2020-01-01"},
        )
        assert response.status_code == 201, response.text
    fake_speech.heard.append("Hallo")
    gemini.reply("Hoi.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws, 18)
        until_done(ws)
    report = client.get("/api/admin/ai/costs", headers=admin_headers).json()
    by_activity = {row["activity"]: row for row in report["by_activity"]}
    # 18 seconds at 2.00 per hour, and 4 characters at 16.00 per million
    assert by_activity["voice_stt"]["cost_eur"] >= 0.01 - 1e-9
    assert by_activity["voice_tts"]["cost_eur"] >= 4 * 16 / 1_000_000 - 1e-12


# --- REQ-BE-132: waiting for an answer ----------------------------------------------------------


def bp_voice(events) -> dict | None:
    return events[-1].get("bp_voice")


def test_expect_reply_after_confirmation(client, make_user, voice, gemini, fake_speech):
    person, headers = make_user("Wacht bevestiging")
    item = add_item(person["id"], "Dokter")
    fake_speech.heard += ["Haal de dokter weg", "ja"]
    # no marker and no question mark: the tool's request for a confirmation decides
    gemini.call("delete_agenda_item", id=item).reply("Ik verwijder de dokter als je dat bevestigt.")
    gemini.call("delete_agenda_item", id=item, confirmed=True).reply("Verwijderd.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        first = until_done(ws)
        say(ws)
        second = until_done(ws)
    assert bp_voice(first) == {"expect_reply": True}
    assert bp_voice(second) == {"expect_reply": False}


def test_expect_reply_marker(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Wacht marker")
    fake_speech.heard.append("Zet iets in de agenda")
    gemini.reply("Voor wie is het? Zeg maar welke naam. [Antwoord]")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        events = until_done(ws)
    assert bp_voice(events) == {"expect_reply": True}
    texts = [e.get("delta", "") for e in events if e["type"] == "response.output_audio_transcript.delta"]
    texts += [e["transcript"] for e in events if e["type"] == "response.output_audio_transcript.done"]
    texts += [c["transcript"] for c in events[-1]["response"]["output"][0]["content"]]
    texts += [text for text, _lang, _voice in fake_speech.spoken]
    assert texts and not any("antwoord" in t.lower() for t in texts)
    assert events[-3]["transcript"] == "Voor wie is het? Zeg maar welke naam."
    assert voice_session.strip_reply_marker("Wil je dat?[antwoord] Goed.") == ("Wil je dat? Goed.", True)


def test_expect_reply_not_understood(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Wacht stil")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        events = until_done(ws)
    assert events[-3]["transcript"] == "Sorry, dat verstond ik niet."
    assert bp_voice(events) == {"expect_reply": True}


def test_no_expect_reply_for_question_mark(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Wacht niet")
    fake_speech.heard.append("Ik heb mijn kamer opgeruimd")
    gemini.reply("Goed gedaan, toch?")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        events = until_done(ws)
    assert events[-1]["response"]["status"] == "completed"
    assert bp_voice(events) == {"expect_reply": False}


def test_no_bp_voice_without_answer(client, make_user, voice, gemini, fake_speech, monkeypatch):
    _person, headers = make_user("Geen antwoord")
    # a device tool call
    fake_speech.heard.append("Zet een timer van vijf minuten")
    gemini.call("device_timer_start", seconds=300).reply("De timer loopt.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        ws.send_json({"type": "session.update", "session": {"tools": [TIMER]}})
        ws.receive_json()
        say(ws)
        events = until_done(ws)
        assert events[-2]["item"]["type"] == "function_call"
        assert bp_voice(events) is None
        call = events[-2]["item"]
        output = {"type": "function_call_output", "call_id": call["call_id"], "output": '{"ok": true}'}
        ws.send_json({"type": "conversation.item.create", "item": output})
        ws.receive_json()
        ws.send_json({"type": "response.create"})
        assert bp_voice(until_done(ws)) == {"expect_reply": False}

    # failed
    fake_speech.heard.append("Hallo")
    fake_speech.tts_fails = True
    gemini.reply("Hoi.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        events = until_done(ws)
    assert events[-1]["response"]["status"] == "failed" and bp_voice(events) is None
    fake_speech.tts_fails = False

    # cancelled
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
        while (event := ws.receive_json())["type"] != "response.done":
            pass
        second.set()
    assert event["response"]["status"] == "cancelled" and "bp_voice" not in event


def test_voice_prompt_explains_marker(client, make_user, voice, gemini, fake_speech):
    _person, headers = make_user("Prompt marker")
    fake_speech.heard.append("Hallo")
    gemini.reply("Hoi.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        until_done(ws)
    assert voice_session.REPLY_PROMPT in gemini.requests[0]["system"]
    assert voice_session.REPLY_MARKER in voice_session.REPLY_PROMPT
    client.post("/api/ai/messages", headers=headers, json={"text": "Hallo"})
    assert voice_session.REPLY_PROMPT not in gemini.requests[-1]["system"]


# --- REQ-BE-133: waiting for an answer in the AI log ----------------------------------------------


def stt_calls(person_id: int) -> list[AiCall]:
    db = SessionLocal()
    try:
        return (
            db.query(AiCall)
            .filter(AiCall.person_id == person_id, AiCall.activity == "voice_stt")
            .order_by(AiCall.id)
            .all()
        )
    finally:
        db.close()


def test_expect_reply_logged(client, admin_headers, make_user, voice, gemini, fake_speech):
    person, headers = make_user("Wacht log")
    fake_speech.heard += ["Zet iets in de agenda", "Voor mij", "Hallo"]
    gemini.reply("Voor wie is het? [antwoord]").reply("Goed gedaan, toch?")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        say(ws)
        until_done(ws)
        say(ws)
        until_done(ws)
    # nothing heard on a new connection, and no next turn after it
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        fake_speech.heard.clear()
        say(ws)
        until_done(ws)
    outcomes = [(c.expect_reply, c.replied) for c in stt_calls(person["id"])]
    assert outcomes == [("marker", True), ("none", False), ("not_heard", False)]

    listed = client.get("/api/admin/ai/calls", headers=admin_headers, params={"activity": "voice_stt"}).json()
    mine = [c for c in listed["items"] if c["person"] and c["person"]["id"] == person["id"]]
    assert {(c["expect_reply"], c["replied"]) for c in mine} == set(outcomes)
