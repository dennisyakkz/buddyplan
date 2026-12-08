"""Speech services (REQ-BE-122): speech to text and text to speech behind their own interfaces.

Audio in and out is PCM, 16-bit little-endian mono at 24 kHz (REQ-BE-124). Every call is recorded in
the AI call log (REQ-BE-130).
"""

import logging
import re
import struct
import time
from array import array
from typing import Protocol
from xml.sax.saxutils import escape

import requests

from app.models import VoiceConfig
from app.services import ai_monitoring

logger = logging.getLogger(__name__)

SAMPLE_RATE = 24000
BYTES_PER_SECOND = SAMPLE_RATE * 2
REQUEST_TIMEOUT_SECONDS = 30


class SpeechUnavailable(Exception):
    """A speech service failed or could not be reached."""


class SpeechToText(Protocol):
    def transcribe(self, pcm: bytes, language: str) -> str:
        """The text heard in pcm (24 kHz), '' when nothing was recognised."""


class TextToSpeech(Protocol):
    def synthesize(self, text: str, language: str, voice: str) -> bytes:
        """text spoken in voice, as 24 kHz PCM."""


def audio_ms(pcm: bytes) -> int:
    return len(pcm) * 1000 // BYTES_PER_SECOND


# --- Azure AI Speech ------------------------------------------------------------------------------


def resample_24k_to_16k(pcm: bytes) -> bytes:
    """Two samples out for every three in: the first, and the mean of the other two."""
    samples = array("h")
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    if struct.pack("=h", 1) != struct.pack("<h", 1):
        samples.byteswap()
    a, b, c = samples[0::3], samples[1::3], samples[2::3]
    out = array("h")
    for i in range(len(c)):
        out.append(a[i])
        out.append((b[i] + c[i]) // 2)
    if struct.pack("=h", 1) != struct.pack("<h", 1):
        out.byteswap()
    return out.tobytes()


def wav(pcm: bytes, rate: int) -> bytes:
    """A WAV file around 16-bit mono PCM."""
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(pcm),
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        rate,
        rate * 2,
        2,
        16,
        b"data",
        len(pcm),
    )
    return header + pcm


def _error(response) -> str:
    return f"{response.status_code}: {response.text[:200]}"


class AzureSpeechToText:
    """Azure's REST API for short audio (up to 60 seconds; a turn is at most 30, REQ-BE-129)."""

    model = "azure-stt"

    def __init__(self, key: str, region: str):
        self.key, self.region = key, region

    def transcribe(self, pcm: bytes, language: str) -> str:
        response = requests.post(
            f"https://{self.region}.stt.speech.microsoft.com/speech/recognition/conversation/cognitiveservices/v1",
            params={"language": language, "format": "simple"},
            headers={
                "Ocp-Apim-Subscription-Key": self.key,
                "Content-Type": "audio/wav; codecs=audio/pcm; samplerate=16000",
                "Accept": "application/json",
            },
            data=wav(resample_24k_to_16k(pcm), 16000),
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if response.status_code != 200:
            raise SpeechUnavailable(_error(response))
        data = response.json()
        status = data.get("RecognitionStatus")
        if status in ("NoMatch", "InitialSilenceTimeout", "BabbleTimeout"):
            return ""
        if status != "Success":
            raise SpeechUnavailable(f"RecognitionStatus {status}")
        return (data.get("DisplayText") or "").strip()


class AzureTextToSpeech:
    """Azure's REST API for text to speech, straight to 24 kHz PCM."""

    model = "azure-tts"

    def __init__(self, key: str, region: str):
        self.key, self.region = key, region

    def synthesize(self, text: str, language: str, voice: str) -> bytes:
        ssml = (
            f"<speak version='1.0' xml:lang='{escape(language)}'>"
            f"<voice name='{escape(voice)}'>{escape(text)}</voice></speak>"
        )
        response = requests.post(
            f"https://{self.region}.tts.speech.microsoft.com/cognitiveservices/v1",
            headers={
                "Ocp-Apim-Subscription-Key": self.key,
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": "raw-24khz-16bit-mono-pcm",
                "User-Agent": "Buddyplan",
            },
            data=ssml.encode("utf-8"),
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if response.status_code != 200:
            raise SpeechUnavailable(_error(response))
        return response.content


def make_stt(cfg: VoiceConfig) -> SpeechToText:
    """The configured speech to text service (REQ-BE-122)."""
    if cfg.stt_provider == "azure":
        return AzureSpeechToText(cfg.stt_key or "", cfg.stt_region or "")
    raise SpeechUnavailable(f"Onbekende dienst: {cfg.stt_provider}")


def make_tts(cfg: VoiceConfig) -> TextToSpeech:
    if cfg.tts_provider == "azure":
        return AzureTextToSpeech(cfg.tts_key or "", cfg.tts_region or "")
    raise SpeechUnavailable(f"Onbekende dienst: {cfg.tts_provider}")


# --- recorded calls (REQ-BE-130) ------------------------------------------------------------------


def transcribe(stt: SpeechToText, pcm: bytes, language: str, person_id: int | None) -> str:
    started = time.monotonic()
    try:
        text = stt.transcribe(pcm, language)
    except Exception as exc:
        _record(stt, "voice_stt", person_id, started, status="error", audio=audio_ms(pcm), error=str(exc))
        raise SpeechUnavailable(str(exc)) from exc
    _record(stt, "voice_stt", person_id, started, status="ok" if text else "empty", audio=audio_ms(pcm), text=text)
    return text


def synthesize(tts: TextToSpeech, text: str, language: str, voice: str, person_id: int | None) -> bytes:
    started = time.monotonic()
    try:
        pcm = tts.synthesize(text, language, voice)
    except Exception as exc:
        _record(tts, "voice_tts", person_id, started, status="error", characters=len(text), error=str(exc))
        raise SpeechUnavailable(str(exc)) from exc
    _record(tts, "voice_tts", person_id, started, status="ok", characters=len(text), text=text)
    return pcm


def _record(service, activity, person_id, started, *, status, audio=0, characters=0, error=None, text=None):
    ai_monitoring.record_speech_call(
        person_id=person_id,
        activity=activity,
        model=getattr(service, "model", type(service).__name__),
        status=status,
        duration_ms=int((time.monotonic() - started) * 1000),
        audio_ms=audio,
        characters=characters,
        error_message=error,
        text=text,
    )


# --- sentences ------------------------------------------------------------------------------------

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9'\"(À-Ý])")


def sentences(text: str) -> list[str]:
    """The answer in sentences, so the first can be spoken while the rest is still made (REQ-BE-125)."""
    return [part.strip() for part in _SENTENCE_END.split(text.strip()) if part.strip()]
