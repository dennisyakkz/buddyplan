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


def test_azure_speech_to_text(monkeypatch):
    """Through the Speech SDK (REQ-BE-150); the details are in test_voice_stt.test_azure_stream."""
    from tests.test_voice_stt import FakeSdk  # noqa: PLC0415

    sdk = FakeSdk()
    monkeypatch.setattr(speech, "_sdk", lambda: sdk)
    sdk.script = [sdk.recognized("Hallo daar.", [("Hallo daar.", 0.9)])]
    rec = speech.AzureSpeechToText("key-1", "westeurope").start("nl-NL", [])
    rec.write(b"\x00\x00" * 2400)
    assert rec.finish().text == "Hallo daar."
    assert len(sdk.recognizers[0].stream.data) == 2 * 1600  # 0.1 s at 16 kHz
    sdk.script = [sdk.nomatch()]
    assert speech.AzureSpeechToText("key-1", "westeurope").start("nl-NL", []).finish().text == ""


def test_azure_sdk_loads():
    """The real Speech SDK and its native library load here, without calling Azure."""
    sdk = speech._sdk()
    config = sdk.SpeechConfig(subscription="0" * 32, region="germanywestcentral")
    fmt = sdk.audio.AudioStreamFormat(samples_per_second=16000, bits_per_sample=16, channels=1)
    stream = sdk.audio.PushAudioInputStream(fmt)
    recognizer = sdk.SpeechRecognizer(speech_config=config, audio_config=sdk.audio.AudioConfig(stream=stream))
    sdk.PhraseListGrammar.from_recognizer(recognizer).addPhrase("Fiona")
    stream.close()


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
