"""Speech services (REQ-BE-122): speech to text and text to speech behind their own interfaces.

Audio in and out is PCM, 16-bit little-endian mono at 24 kHz (REQ-BE-124). Every call is recorded in
the AI call log (REQ-BE-130).

Speech to text runs while the user speaks (REQ-BE-150): a turn starts a Recognition, writes the audio to
it as it arrives and finishes it at the commit. A service that can only take the whole audio implements
``transcribe``; it is then wrapped so it looks the same.
"""

import json
import logging
import re
import struct
import threading
import time
from array import array
from dataclasses import dataclass, field
from typing import Protocol
from xml.sax.saxutils import escape

import requests

from app.models import VoiceConfig
from app.services import ai_monitoring

logger = logging.getLogger(__name__)

SAMPLE_RATE = 24000
BYTES_PER_SECOND = SAMPLE_RATE * 2
REQUEST_TIMEOUT_SECONDS = 30
FINISH_TIMEOUT_SECONDS = 15  # after the commit, for the end of the speech
MAX_ALTERNATIVES = 5  # REQ-BE-153


class SpeechUnavailable(Exception):
    """A speech service failed or could not be reached."""


@dataclass
class Heard:
    """What speech to text made of a turn: the text, and the alternatives it considered (REQ-BE-153)."""

    text: str
    alternatives: list[dict] = field(default_factory=list)  # {"text", "confidence"}, best first


class Recognition(Protocol):
    """The recognition of one turn, fed while the user speaks."""

    def write(self, pcm: bytes) -> None:
        """More audio (24 kHz)."""

    def finish(self) -> Heard:
        """The end of the audio: blocks until the text is known."""

    def stop(self) -> None:
        """Stop without a result (cleared, too long, connection closed)."""


class SpeechToText(Protocol):
    def start(self, language: str, phrases: list[str]) -> Recognition:
        """Start recognising a turn, with a word list (REQ-BE-151)."""


class TranscribingSpeechToText(Protocol):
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


class Resampler:
    """24 kHz to 16 kHz for audio that arrives in pieces: keeps the samples that do not make three."""

    def __init__(self):
        self.rest = b""

    def feed(self, pcm: bytes) -> bytes:
        data = self.rest + pcm
        usable = len(data) // 6 * 6
        self.rest = data[usable:]
        return resample_24k_to_16k(data[:usable])


class BufferedRecognition:
    """A Recognition around a service that only takes the whole audio."""

    def __init__(self, stt: TranscribingSpeechToText, language: str):
        self.stt, self.language = stt, language
        self.audio = bytearray()

    def write(self, pcm: bytes) -> None:
        self.audio.extend(pcm)

    def finish(self) -> Heard:
        return Heard(self.stt.transcribe(bytes(self.audio), self.language))

    def stop(self) -> None:
        self.audio.clear()


def _sdk():
    import azure.cognitiveservices.speech as speechsdk  # noqa: PLC0415 (large; only when speech is used)

    return speechsdk


def combine_alternatives(segments: list[list[dict]]) -> list[dict]:
    """Alternatives for the whole turn from those of each recognised part: the best text, and the best text
    with one part replaced by one of its alternatives; the confidence is the mean over the parts."""
    segments = [seg for seg in segments if seg]
    if not segments:
        return []
    best = [seg[0] for seg in segments]

    def whole(parts: list[dict]) -> dict:
        text = " ".join(p["text"] for p in parts if p["text"]).strip()
        return {"text": text, "confidence": round(sum(p["confidence"] for p in parts) / len(parts), 3)}

    found = [whole(best)]
    for i, seg in enumerate(segments):
        for alt in seg[1:]:
            found.append(whole(best[:i] + [alt] + best[i + 1 :]))
    unique, seen = [], set()
    for alt in [found[0]] + sorted(found[1:], key=lambda a: -a["confidence"]):
        if alt["text"] and alt["text"].lower() not in seen:
            seen.add(alt["text"].lower())
            unique.append(alt)
    return unique[:MAX_ALTERNATIVES]


def _nbest(result_json: str) -> list[dict]:
    try:
        data = json.loads(result_json or "{}")
    except ValueError:
        return []
    alternatives = []
    for item in data.get("NBest") or []:
        text = (item.get("Display") or "").strip()
        if text:
            alternatives.append({"text": text, "confidence": float(item.get("Confidence") or 0)})
    return alternatives


class AzureRecognition:
    """One turn through the Azure Speech SDK: a push stream, continuous recognition so a pause does not end
    it, the word list as a phrase list, and the detailed result for the alternatives."""

    def __init__(self, key: str, region: str, language: str, phrases: list[str]):
        sdk = self.sdk = _sdk()
        config = sdk.SpeechConfig(subscription=key, region=region)
        config.speech_recognition_language = language
        config.output_format = sdk.OutputFormat.Detailed
        fmt = sdk.audio.AudioStreamFormat(samples_per_second=16000, bits_per_sample=16, channels=1)
        self.stream = sdk.audio.PushAudioInputStream(fmt)
        self.recognizer = sdk.SpeechRecognizer(
            speech_config=config, audio_config=sdk.audio.AudioConfig(stream=self.stream)
        )
        if phrases:
            grammar = sdk.PhraseListGrammar.from_recognizer(self.recognizer)
            for phrase in phrases:
                grammar.addPhrase(phrase)
        self.resampler = Resampler()
        self.lock = threading.Lock()
        self.texts: list[str] = []
        self.segments: list[list[dict]] = []
        self.error: str | None = None
        self.done = threading.Event()
        self.closed = self.ended = False
        self.recognizer.recognized.connect(self._recognized)
        self.recognizer.canceled.connect(self._canceled)
        self.recognizer.session_stopped.connect(self._session_stopped)
        self.events: list[str] = []  # what happened after the end of the audio, for the log
        self.closed_at: float | None = None
        self.recognizer.start_continuous_recognition_async()

    def _recognized(self, evt) -> None:
        result = evt.result
        if result.reason != self.sdk.ResultReason.RecognizedSpeech or not (result.text or "").strip():
            return
        with self.lock:
            self._event("recognized")
            self.texts.append(result.text.strip())
            self.segments.append(_nbest(result.json) or [{"text": result.text.strip(), "confidence": 0.0}])

    def _canceled(self, evt) -> None:
        """Only an error ends the turn here. The end of the stream is also reported as canceled, possibly before
        the last part of the speech is recognised: the turn ends with session_stopped (REQ-BE-150)."""
        details = evt.cancellation_details
        self._event(f"canceled:{details.reason}")
        if details.reason == self.sdk.CancellationReason.Error:
            self.error = f"{details.error_code}: {(details.error_details or '')[:200]}"
            self.done.set()

    def _session_stopped(self, _evt) -> None:
        self._event("session_stopped")
        self.done.set()

    def _event(self, name: str) -> None:
        if self.closed_at is not None:
            self.events.append(f"{name}@{int((time.monotonic() - self.closed_at) * 1000)}ms")

    def write(self, pcm: bytes) -> None:
        if not self.closed:
            self.stream.write(self.resampler.feed(pcm))

    def finish(self) -> Heard:
        self.closed = True
        self.closed_at = time.monotonic()
        self.stream.close()
        ended = self.done.wait(FINISH_TIMEOUT_SECONDS)
        self._end()
        logger.info(
            "Speech to text: %d parts; after the end of the audio: %s",
            len(self.texts),
            ", ".join(self.events) or "nothing",
        )
        if self.error:
            raise SpeechUnavailable(self.error)
        if not ended:
            raise SpeechUnavailable("Geen resultaat van de spraakherkenning")
        with self.lock:
            return Heard(" ".join(self.texts).strip(), combine_alternatives(self.segments))

    def stop(self) -> None:
        if not self.closed:
            self.closed = True
            self.stream.close()
        self._end()

    def _end(self) -> None:
        """Wait until the recognizer has stopped (in the worker thread that finishes or stops the turn): one
        that is dropped while its threads still run can bring the process down."""
        if self.ended:
            return
        self.ended = True
        try:
            self.recognizer.stop_continuous_recognition_async().get()
        except Exception:
            logger.debug("Stopping the recognizer failed", exc_info=True)


class AzureSpeechToText:
    """Azure AI Speech through its Speech SDK (REQ-BE-150): recognition while the user speaks."""

    model = "azure-stt"

    def __init__(self, key: str, region: str):
        self.key, self.region = key, region

    def start(self, language: str, phrases: list[str]) -> Recognition:
        try:
            return AzureRecognition(self.key, self.region, language, phrases)
        except Exception as exc:
            raise SpeechUnavailable(str(exc)) from exc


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


class RecordedRecognition:
    """A Recognition whose call is recorded in the AI call log (REQ-BE-130, REQ-BE-150): once, with the length
    of the audio sent, also when it was stopped. Failures become SpeechUnavailable."""

    def __init__(self, stt, recognition: Recognition, person_id: int | None, phrases: list[str] | None = None):
        self.stt, self.inner, self.person_id = stt, recognition, person_id
        self.phrases = phrases or []
        self.started = time.monotonic()
        self.sent = 0
        self.failed: str | None = None
        self.ended = False
        self.call_id: int | None = None  # the record in the AI call log (REQ-BE-133)

    def write(self, pcm: bytes) -> None:
        if self.ended or self.failed:
            return
        self.sent += len(pcm)
        try:
            self.inner.write(pcm)
        except Exception as exc:
            logger.warning("Speech to text failed while writing: %s", exc)
            self.failed = str(exc)

    def finish(self) -> Heard:
        if self.ended:
            raise SpeechUnavailable("Al afgerond")
        self.ended = True
        try:
            if self.failed:
                raise SpeechUnavailable(self.failed)
            heard = self.inner.finish()
        except Exception as exc:
            self.inner_stop()
            self._record("error", error=str(exc))
            raise SpeechUnavailable(str(exc)) from exc
        self._record("ok" if heard.text else "empty", text=heard.text)
        return heard

    def stop(self) -> None:
        if self.ended:
            return
        self.ended = True
        self.inner_stop()
        self._record("empty")

    def inner_stop(self) -> None:
        try:
            self.inner.stop()
        except Exception:
            logger.debug("Stopping a recognition failed", exc_info=True)

    def _record(self, status: str, *, error: str | None = None, text: str | None = None) -> None:
        self.call_id = _record(
            self.stt,
            "voice_stt",
            self.person_id,
            self.started,
            status=status,
            audio=self.sent * 1000 // BYTES_PER_SECOND,
            error=error,
            text=text,
        )


def start_recognition(stt, language: str, phrases: list[str], person_id: int | None) -> RecordedRecognition:
    """Start recognising a turn (REQ-BE-150); a failure to start is recorded and raised as SpeechUnavailable."""
    started = time.monotonic()
    try:
        recognition = stt.start(language, phrases) if hasattr(stt, "start") else BufferedRecognition(stt, language)
    except Exception as exc:
        _record(stt, "voice_stt", person_id, started, status="error", error=str(exc))
        raise SpeechUnavailable(str(exc)) from exc
    return RecordedRecognition(stt, recognition, person_id, phrases)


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
    return ai_monitoring.record_speech_call(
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
