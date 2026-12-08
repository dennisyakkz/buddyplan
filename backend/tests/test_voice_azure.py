"""REQ-BE-122: the Azure AI Speech services, with the HTTP calls replaced."""

import struct
from types import SimpleNamespace

import pytest

from app.services.voice import speech


class FakeResponse:
    def __init__(self, status_code=200, json_data=None, content=b"", text=""):
        self.status_code, self._json, self.content, self.text = status_code, json_data, content, text

    def json(self):
        return self._json


@pytest.fixture
def posted(monkeypatch):
    calls = []
    answers = []

    def post(url, **kwargs):
        calls.append({"url": url, **kwargs})
        return answers.pop(0)

    monkeypatch.setattr(speech.requests, "post", post)
    return SimpleNamespace(calls=calls, answers=answers)


def pcm(*samples: int) -> bytes:
    return struct.pack(f"<{len(samples)}h", *samples)


def test_resample_24k_to_16k():
    assert speech.resample_24k_to_16k(pcm(10, 20, 40, -6, -8, -10)) == pcm(10, 30, -6, -9)
    assert len(speech.resample_24k_to_16k(b"\x00\x00" * 24000)) == 2 * 16000


def test_azure_speech_to_text(posted):
    posted.answers.append(FakeResponse(json_data={"RecognitionStatus": "Success", "DisplayText": "Hallo daar."}))
    stt = speech.AzureSpeechToText("key-1", "westeurope")
    assert stt.transcribe(b"\x00\x00" * 2400, "nl-NL") == "Hallo daar."
    call = posted.calls[0]
    assert call["url"].startswith("https://westeurope.stt.speech.microsoft.com/")
    assert call["params"]["language"] == "nl-NL"
    assert call["headers"]["Ocp-Apim-Subscription-Key"] == "key-1"
    assert "samplerate=16000" in call["headers"]["Content-Type"]
    body = call["data"]
    assert body[:4] == b"RIFF" and body[8:12] == b"WAVE"
    assert struct.unpack("<I", body[24:28])[0] == 16000
    assert len(body) == 44 + 2 * 1600  # 0.1 s at 16 kHz

    posted.answers.append(FakeResponse(json_data={"RecognitionStatus": "NoMatch"}))
    assert stt.transcribe(b"\x00\x00" * 2400, "nl-NL") == ""
    posted.answers.append(FakeResponse(status_code=401, text="Unauthorized"))
    with pytest.raises(speech.SpeechUnavailable):
        stt.transcribe(b"\x00\x00" * 2400, "nl-NL")


def test_azure_text_to_speech(posted):
    posted.answers.append(FakeResponse(content=b"\x01\x02" * 100))
    tts = speech.AzureTextToSpeech("key-2", "northeurope")
    assert tts.synthesize("Jan & Piet <3", "nl-NL", "nl-NL-FennaNeural") == b"\x01\x02" * 100
    call = posted.calls[0]
    assert call["url"] == "https://northeurope.tts.speech.microsoft.com/cognitiveservices/v1"
    assert call["headers"]["X-Microsoft-OutputFormat"] == "raw-24khz-16bit-mono-pcm"
    ssml = call["data"].decode()
    assert "<voice name='nl-NL-FennaNeural'>Jan &amp; Piet &lt;3</voice>" in ssml
    assert "xml:lang='nl-NL'" in ssml

    posted.answers.append(FakeResponse(status_code=429, text="Too many requests"))
    with pytest.raises(speech.SpeechUnavailable):
        tts.synthesize("Hoi", "nl-NL", "nl-NL-FennaNeural")


def test_providers_from_settings():
    cfg = SimpleNamespace(
        stt_provider="azure", stt_key="a", stt_region="r", tts_provider="azure", tts_key="b", tts_region="s"
    )
    assert isinstance(speech.make_stt(cfg), speech.AzureSpeechToText)
    assert isinstance(speech.make_tts(cfg), speech.AzureTextToSpeech)


def test_sentences():
    assert speech.sentences("Morgen zwemles. Daarna oma! Om 10:30? Ja.") == [
        "Morgen zwemles.",
        "Daarna oma!",
        "Om 10:30?",
        "Ja.",
    ]
    assert speech.sentences("Het is 12.00 uur. Klaar.") == ["Het is 12.00 uur.", "Klaar."]
