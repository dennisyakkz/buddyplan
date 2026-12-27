"""REQ-BE-150 .. 153: speech recognised while it arrives, with a word list, and the alternatives kept.

The voice turns run as in test_voice.py, with a streaming fake for speech to text. The Azure implementation
is tested against a fake of the Speech SDK.
"""

import base64
import json
import threading
import time
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.database import SessionLocal
from app.models import AgendaItem, AiCall, Task, VoiceTurn
from app.services.voice import phrases, speech
from tests import test_voice, test_voice_data
from tests.test_voice import SECOND, browser, connect, opened, until_done, voice_token
from tests.test_voice_data import turns

# Fixtures of the voice tests: the AI buddy and voice switched on, fake Gemini, fake text to speech, and
# voice data collected with a user who may train the AI
voice = test_voice.voice
gemini = test_voice.gemini
fake_speech = test_voice.fake_speech
collecting = test_voice_data.collecting
trainer = test_voice_data.trainer


class FakeRecognition:
    def __init__(self, outer, language: str, words: list[str]):
        self.outer, self.language, self.phrases = outer, language, words
        self.audio = bytearray()
        self.finished = self.stopped = False

    def write(self, pcm: bytes) -> None:
        if self.outer.write_fails:
            raise RuntimeError("stream down")
        self.audio.extend(pcm)

    def finish(self) -> speech.Heard:
        self.finished = True
        result = self.outer.results.pop(0) if self.outer.results else speech.Heard("")
        if isinstance(result, Exception):
            raise result
        return result

    def stop(self) -> None:
        self.stopped = True


class StreamingStt:
    """Speech to text that is fed while the user speaks; each finish gives the next scripted result."""

    model = "fake-stream"

    def __init__(self):
        self.recognitions: list[FakeRecognition] = []
        self.results: list = []
        self.start_fails = 0
        self.write_fails = False

    def start(self, language: str, words: list[str]) -> FakeRecognition:
        if self.start_fails:
            self.start_fails -= 1
            raise RuntimeError("start down")
        rec = FakeRecognition(self, language, list(words))
        self.recognitions.append(rec)
        return rec


@pytest.fixture
def stream(monkeypatch, fake_speech):
    stt = StreamingStt()
    monkeypatch.setattr(speech, "make_stt", lambda cfg: stt)
    phrases.clear_cache()
    yield stt
    phrases.clear_cache()


def append(ws, audio: bytes = SECOND) -> None:
    ws.send_json({"type": "input_audio_buffer.append", "audio": base64.b64encode(audio).decode()})


def sync(ws) -> list[dict]:
    """Wait until the backend has handled everything sent so far (it handles events in order)."""
    ws.send_json({"type": "session.update", "session": {}})
    events = []
    while (event := ws.receive_json())["type"] != "session.updated":
        events.append(event)
    return events


def answer(ws) -> list[dict]:
    ws.send_json({"type": "input_audio_buffer.commit"})
    ws.send_json({"type": "response.create"})
    return until_done(ws)


def transcript(events) -> str:
    return next(e for e in events if e["type"] == "conversation.item.input_audio_transcription.completed")["transcript"]


def wait_for(condition, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


def stt_calls(person_id: int) -> list[AiCall]:
    db = SessionLocal()
    try:
        calls = (
            db.query(AiCall)
            .filter(AiCall.person_id == person_id, AiCall.activity == "voice_stt")
            .order_by(AiCall.id)
            .all()
        )
        for c in calls:
            db.expunge(c)
        return calls
    finally:
        db.close()


# --- REQ-BE-150 -----------------------------------------------------------------------------------


def test_stream_starts_at_first_append(client, make_user, voice, gemini, stream):
    _person, headers = make_user("Stroom")
    stream.results += [speech.Heard("Hallo"), speech.Heard("Nog iets")]
    gemini.reply("Hoi.").reply("Ja.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        append(ws)
        sync(ws)
        assert len(stream.recognitions) == 1
        rec = stream.recognitions[0]
        assert bytes(rec.audio) == SECOND and not rec.finished and rec.language == "nl-NL"
        append(ws)
        sync(ws)
        assert len(rec.audio) == 2 * len(SECOND) and len(stream.recognitions) == 1
        events = answer(ws)
        assert rec.finished and transcript(events) == "Hallo"
        assert gemini.requests[-1]["contents"][-1]["parts"][0]["text"] == "Hallo"

        # the next turn of the connection gets a recognition of its own
        append(ws)
        sync(ws)
        assert len(stream.recognitions) == 2
        assert transcript(answer(ws)) == "Nog iets"


def test_stream_parts_joined(monkeypatch):
    sdk = FakeSdk()
    monkeypatch.setattr(speech, "_sdk", lambda: sdk)
    sdk.script = [
        sdk.recognized("Wanneer moet", [("Wanneer moet", 0.9)]),
        sdk.nomatch(),  # a pause
        sdk.end_of_stream(),  # the end of the stream may be reported before the last part
        sdk.recognized("Viola voetballen?", [("Viola voetballen?", 0.6), ("Fiona voetballen?", 0.55)]),
    ]
    rec = speech.AzureSpeechToText("key", "germanywestcentral").start("nl-NL", [])
    rec.write(b"\x00\x00" * 2400)
    heard = rec.finish()
    assert heard.text == "Wanneer moet Viola voetballen?"
    assert heard.alternatives == [
        {"text": "Wanneer moet Viola voetballen?", "confidence": 0.75},
        {"text": "Wanneer moet Fiona voetballen?", "confidence": 0.725},
    ]
    assert speech.combine_alternatives([[{"text": f"w{i}", "confidence": 1 - i / 10} for i in range(8)]])[-1] == {
        "text": "w4",
        "confidence": 0.6,
    }


def test_stream_stopped(client, make_user, voice, gemini, stream):
    _person, headers = make_user("Gestopt")
    stream.results.append(speech.Heard("Tweede"))
    gemini.reply("Ok.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        # cleared
        append(ws)
        ws.send_json({"type": "input_audio_buffer.clear"})
        assert sync(ws)[-1]["type"] == "input_audio_buffer.cleared"
        cleared = stream.recognitions[0]
        assert cleared.stopped and not cleared.finished
        # too long
        append(ws)
        append(ws, SECOND * 30)
        assert any(e.get("error", {}).get("code") == "turn_too_long" for e in sync(ws))
        too_long = stream.recognitions[1]
        assert too_long.stopped and not too_long.finished
        ws.send_json({"type": "input_audio_buffer.commit"})
        sync(ws)
        # committed twice without asking for an answer: the first is not used
        append(ws)
        ws.send_json({"type": "input_audio_buffer.commit"})
        sync(ws)
        append(ws)
        events = answer(ws)
        assert stream.recognitions[2].stopped and not stream.recognitions[2].finished
        assert stream.recognitions[3].finished and transcript(events) == "Tweede"
        # the connection closes while the user speaks
        append(ws)
        sync(ws)
        last = stream.recognitions[4]
    assert wait_for(lambda: last.stopped) and not last.finished


def test_stream_failure(client, make_user, voice, gemini, stream):
    _person, headers = make_user("Faalt")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        # fails at the end
        stream.results.append(RuntimeError("stt down"))
        append(ws)
        events = answer(ws)
        assert any(e.get("error", {}).get("code") == "speech_to_text_failed" for e in events)
        assert events[-1]["response"]["status"] == "failed"
        # fails while the audio is written
        stream.write_fails = True
        append(ws)
        append(ws)
        events = answer(ws)
        assert events[-1]["response"]["status"] == "failed"
        stream.write_fails = False

        # does not start while the user speaks: the whole audio is recognised at the end
        stream.start_fails = 1
        stream.results.append(speech.Heard("Toch verstaan"))
        gemini.reply("Mooi.")
        count = len(stream.recognitions)
        append(ws)
        append(ws)
        sync(ws)
        assert len(stream.recognitions) == count
        events = answer(ws)
        assert transcript(events) == "Toch verstaan" and events[-1]["response"]["status"] == "completed"
        assert bytes(stream.recognitions[-1].audio) == SECOND * 2


def test_stream_logged(client, make_user, voice, gemini, stream):
    person, headers = make_user("Gelogd")
    stream.results.append(speech.Heard("Hallo"))
    gemini.reply("Hoi.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        append(ws)
        append(ws)
        answer(ws)
        append(ws)
        ws.send_json({"type": "input_audio_buffer.clear"})
        sync(ws)
    calls = stt_calls(person["id"])
    assert [(c.model, c.status, c.audio_ms) for c in calls] == [
        ("fake-stream", "ok", 2000),
        ("fake-stream", "empty", 1000),
    ]


# --- the Azure Speech SDK -------------------------------------------------------------------------


class FakeSdk:
    """The parts of azure.cognitiveservices.speech the backend uses. Closing the stream plays the script."""

    class OutputFormat:
        Detailed = "detailed"

    class ResultReason:
        RecognizedSpeech = "recognized"
        NoMatch = "nomatch"

    class CancellationReason:
        Error = "error"
        EndOfStream = "end_of_stream"

    def __init__(self):
        self.script: list[tuple[str, object]] = []
        self.ends = True  # session_stopped after the script
        self.fail_start = False
        self.configs, self.recognizers, self.formats = [], [], []
        sdk = self

        class SpeechConfig:
            def __init__(self, subscription, region):
                self.subscription, self.region = subscription, region
                self.speech_recognition_language = self.output_format = None
                sdk.configs.append(self)

        class Stream:
            def __init__(self, fmt):
                self.fmt, self.data, self.closed = fmt, bytearray(), False

            def write(self, data):
                assert not self.closed
                self.data.extend(data)

            def close(self):
                self.closed = True
                sdk.recognizers[-1].play()

        class Signal:
            def __init__(self):
                self.handlers = []

            def connect(self, handler):
                self.handlers.append(handler)

            def fire(self, event):
                for handler in self.handlers:
                    handler(event)

        class Recognizer:
            def __init__(self, speech_config, audio_config):
                self.config, self.stream = speech_config, audio_config.stream
                self.recognized, self.canceled, self.session_stopped = Signal(), Signal(), Signal()
                self.phrases, self.started, self.stopped = [], False, False
                sdk.recognizers.append(self)

            def start_continuous_recognition_async(self):
                if sdk.fail_start:
                    raise RuntimeError("SPXERR_INVALID_ARG")
                self.started = True

            def stop_continuous_recognition_async(self):
                self.stopped = True
                return SimpleNamespace(get=lambda: None)

            def play(self):
                """Like the SDK: the events come later, from a thread of their own, and stop with the recognizer."""
                script, ends = list(sdk.script), sdk.ends

                def run():
                    for kind, event in script:
                        time.sleep(0.01)
                        if self.stopped:
                            return
                        getattr(self, kind).fire(event)
                    if ends and not self.stopped:
                        self.session_stopped.fire(SimpleNamespace())

                threading.Thread(target=run, daemon=True).start()

        class Grammar:
            def __init__(self, recognizer):
                self.recognizer = recognizer

            def addPhrase(self, phrase):  # noqa: N802 (the SDK's name)
                self.recognizer.phrases.append(phrase)

        def stream_format(**kwargs):
            sdk.formats.append(kwargs)
            return kwargs

        self.SpeechConfig = SpeechConfig
        self.SpeechRecognizer = Recognizer
        self.PhraseListGrammar = SimpleNamespace(from_recognizer=Grammar)
        self.audio = SimpleNamespace(
            AudioStreamFormat=stream_format,
            PushAudioInputStream=Stream,
            AudioConfig=lambda stream: SimpleNamespace(stream=stream),
        )

    def recognized(self, text: str, nbest: list[tuple[str, float]]):
        body = json.dumps({"DisplayText": text, "NBest": [{"Display": t, "Confidence": c} for t, c in nbest]})
        return ("recognized", SimpleNamespace(result=SimpleNamespace(reason="recognized", text=text, json=body)))

    def nomatch(self):
        return ("recognized", SimpleNamespace(result=SimpleNamespace(reason="nomatch", text="", json="{}")))

    def end_of_stream(self):
        return (
            "canceled",
            SimpleNamespace(
                cancellation_details=SimpleNamespace(reason="end_of_stream", error_code="NoError", error_details="")
            ),
        )

    def error(self, details: str):
        return (
            "canceled",
            SimpleNamespace(
                cancellation_details=SimpleNamespace(
                    reason="error", error_code="AuthenticationFailure", error_details=details
                )
            ),
        )


def test_azure_stream(monkeypatch):
    sdk = FakeSdk()
    monkeypatch.setattr(speech, "_sdk", lambda: sdk)
    stt = speech.AzureSpeechToText("key-1", "germanywestcentral")
    sdk.script = [sdk.recognized("Wanneer moet Fiona voetballen?", [("Wanneer moet Fiona voetballen?", 0.93)])]
    rec = stt.start("nl-NL", ["Fiona", "FC Club JO15-1"])
    config, recognizer = sdk.configs[0], sdk.recognizers[0]
    assert (config.subscription, config.region, config.speech_recognition_language) == (
        "key-1",
        "germanywestcentral",
        "nl-NL",
    )
    assert config.output_format == "detailed" and recognizer.started
    assert sdk.formats == [{"samples_per_second": 16000, "bits_per_sample": 16, "channels": 1}]
    assert recognizer.phrases == ["Fiona", "FC Club JO15-1"]

    # 24 kHz in pieces of any length becomes 16 kHz: two samples out for every three in
    samples = b"".join(v.to_bytes(2, "little", signed=True) for v in (10, 20, 40, -6, -8, -10))
    rec.write(samples[:5])
    rec.write(samples[5:])
    assert bytes(recognizer.stream.data) == speech.resample_24k_to_16k(samples)
    heard = rec.finish()
    assert heard.text == "Wanneer moet Fiona voetballen?" and heard.alternatives[0]["confidence"] == 0.93
    assert recognizer.stream.closed and recognizer.stopped

    # no word list: no phrase list
    stt.start("nl-NL", []).stop()
    assert sdk.recognizers[1].phrases == [] and sdk.recognizers[1].stream.closed

    # an error from the service
    sdk.script = [sdk.error("401 Unauthorized")]
    with pytest.raises(speech.SpeechUnavailable, match="AuthenticationFailure"):
        stt.start("nl-NL", []).finish()

    # no result in time
    sdk.script, sdk.ends = [], False
    monkeypatch.setattr(speech, "FINISH_TIMEOUT_SECONDS", 0.05)
    with pytest.raises(speech.SpeechUnavailable):
        stt.start("nl-NL", []).finish()

    # cannot start
    sdk.fail_start = True
    with pytest.raises(speech.SpeechUnavailable):
        stt.start("nl-NL", [])


# --- REQ-BE-151 -----------------------------------------------------------------------------------

TODAY = date(2026, 12, 9)


@pytest.fixture
def extra(client, admin_headers, voice):
    def set_words(text: str):
        response = client.put("/api/admin/voice/config", headers=admin_headers, json={"extra_words": text})
        assert response.status_code == 200, response.text
        return response

    yield set_words
    set_words("")


def build() -> list[str]:
    db = SessionLocal()
    try:
        return phrases.build(db, today=TODAY)
    finally:
        db.close()


def test_word_list_contents(make_user, extra, monkeypatch):
    # The test database is shared: other tests' people must not push these words past the limit,
    # which test_word_list_limit covers on its own
    monkeypatch.setattr(phrases, "MAX_PHRASES", 100_000)
    person, _headers = make_user("Fiona")
    extra("FC Club JO15-1\nfiona\nFC CLUB jo15-1")
    db = SessionLocal()
    rows = [
        Task(title="Zwemles drie dagen", repeat_type="once", anchor_date=TODAY + timedelta(days=3)),
        Task(title="Zwemles te vroeg", repeat_type="once", anchor_date=TODAY - timedelta(days=10)),
        Task(title="Kliko buiten zetten", repeat_type="weekly", anchor_date=date(2026, 1, 5)),
        Task(title="Afgelopen taak", repeat_type="weekly", anchor_date=date(2026, 1, 5), end_date=date(2026, 11, 1)),
        AgendaItem(
            person_id=person["id"],
            title="Voetbal thuis tegen SV Other JO15-2",
            repeat_type="once",
            anchor_date=TODAY + timedelta(days=20),
        ),
        AgendaItem(
            person_id=person["id"], title="Te ver weg", repeat_type="once", anchor_date=TODAY + timedelta(days=40)
        ),
        AgendaItem(
            person_id=person["id"],
            title="Kamp meerdere dagen",
            repeat_type="once",
            anchor_date=TODAY - timedelta(days=12),
            last_date=TODAY - timedelta(days=5),
        ),
        VoiceTurn(status="processed", corrected_text="wanneer moet Fiona voetballen", processed_at=TODAY),
        VoiceTurn(status="open", corrected_text="nog niet verwerkt"),
    ]
    db.add_all(rows)
    db.commit()
    try:
        words = build()
    finally:
        for row in rows:
            db.delete(row)
        db.commit()
        db.close()
    assert words[:2] == ["FC Club JO15-1", "fiona"]  # the extra words first, without duplicates
    assert person["name"] in words and "Fiona" not in words  # the first name was already there
    for title in (
        "Zwemles drie dagen",
        "Kliko buiten zetten",
        "Voetbal thuis tegen SV Other JO15-2",
        "Kamp meerdere dagen",
    ):
        assert title in words
    for title in ("Zwemles te vroeg", "Afgelopen taak", "Te ver weg", "nog niet verwerkt"):
        assert title not in words
    order = [words.index(w) for w in ("fiona", person["name"], "Zwemles drie dagen", "wanneer moet Fiona voetballen")]
    assert order == sorted(order)


def test_word_list_limit(extra, monkeypatch):
    extra("Alfa\nBravo\nCharlie")
    monkeypatch.setattr(phrases, "MAX_PHRASES", 2)
    assert build() == ["Alfa", "Bravo"]


def test_word_list_failure(client, make_user, voice, gemini, stream, monkeypatch):
    _person, headers = make_user("Geen lijst")

    def broken(db, today=None):
        raise RuntimeError("database weg")

    monkeypatch.setattr(phrases, "build", broken)
    assert phrases.current() == []
    stream.results.append(speech.Heard("Hallo"))
    gemini.reply("Hoi.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        append(ws)
        events = answer(ws)
    assert events[-1]["response"]["status"] == "completed" and stream.recognitions[0].phrases == []


# --- REQ-BE-152 -----------------------------------------------------------------------------------


def test_extra_words(client, admin_headers, make_user, extra, gemini, stream):
    phrases.current()  # a cached list, which saving the settings replaces
    data = extra("  FC Club JO15-1 \n\n  Viola  ").json()
    assert data["extra_words"] == "FC Club JO15-1\nViola"
    assert client.get("/api/admin/voice/config", headers=admin_headers).json()["extra_words"] == "FC Club JO15-1\nViola"
    _person, headers = make_user("Extra")
    stream.results.append(speech.Heard("Hallo"))
    gemini.reply("Hoi.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        append(ws)
        answer(ws)
    assert stream.recognitions[0].phrases[:2] == ["FC Club JO15-1", "Viola"]


def test_extra_words_limits(client, admin_headers, make_user, extra):
    too_many = "\n".join(f"woord {i}" for i in range(201))
    assert (
        client.put("/api/admin/voice/config", headers=admin_headers, json={"extra_words": too_many}).status_code == 400
    )
    too_long = "x" * 101
    response = client.put("/api/admin/voice/config", headers=admin_headers, json={"extra_words": too_long})
    assert response.status_code == 400 and "100 tekens" in response.json()["detail"]
    extra("\n".join(f"woord {i}" for i in range(199)) + "\n" + "y" * 100)
    _person, headers = make_user("Geen beheerder")
    assert client.get("/api/admin/voice/word-list", headers=headers).status_code == 403


def test_word_list_shown(client, admin_headers, extra):
    extra("FC Club JO15-1")
    data = client.get("/api/admin/voice/word-list", headers=admin_headers).json()
    assert data["words"][0] == "FC Club JO15-1" and data["count"] == len(data["words"]) and data["max"] == 500
    page = browser().get("/admin/ai/voice").text
    assert 'id="voice-extra-words"' in page and "Woordenlijst die nu wordt meegegeven" in page


# --- REQ-BE-153 -----------------------------------------------------------------------------------

ALTERNATIVES = [
    {"text": f"wanneer moet {name} voetballen", "confidence": 0.8 - i / 10}
    for i, name in enumerate(["viola", "Fiona", "Violet", "Fien", "Fio", "Iona"])
]


def test_alternatives_kept(client, make_user, collecting, trainer, gemini, stream):
    person, headers = make_user("Alternatief")
    stream.results.append(speech.Heard("wanneer moet viola voetballen", ALTERNATIVES))
    gemini.call("mark_not_understood", which="current").reply("Wie bedoel je?")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        append(ws)
        answer(ws)
    kept = turns(person["id"])[0]
    assert json.loads(kept.alternatives) == ALTERNATIVES[:5]
    assert json.loads(kept.phrases) == stream.recognitions[0].phrases and person["name"] in json.loads(kept.phrases)
    shown = next(t for t in client.get("/api/ai-training/turns", headers=trainer).json() if t["id"] == kept.id)
    assert shown["alternatives"] == ALTERNATIVES[:5] and shown["phrase_count"] == len(json.loads(kept.phrases))


def test_alternatives_not_given(client, make_user, collecting, gemini, stream):
    _person, headers = make_user("Niet gegeven")
    stream.results.append(speech.Heard("wanneer moet viola voetballen", ALTERNATIVES))
    gemini.reply("Op zaterdag.")
    with connect(client, voice_token(client, headers)) as ws:
        opened(ws)
        append(ws)
        answer(ws)
    request = json.dumps(gemini.requests[-1], ensure_ascii=False)
    assert "wanneer moet viola voetballen" in request and "Violet" not in request and "Fiona voetballen" not in request
