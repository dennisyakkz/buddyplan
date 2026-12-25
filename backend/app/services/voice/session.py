"""A voice connection (REQ-BE-124 .. 129, 132): a subset of the OpenAI Realtime API over a WebSocket.

The device decides when the user has finished speaking (it commits the audio buffer); the backend turns
the audio into text, lets the AI buddy answer, and speaks the answer. Each connection is a conversation
of its own and is forgotten when it closes (REQ-BE-126).

The receive loop runs on the event loop; a turn runs as its own task, with the blocking parts (speech
services, Gemini, the database) in worker threads. A device tool call made by the AI buddy in a worker
thread waits for the device's answer, which the receive loop hands over.
"""

import asyncio
import base64
import binascii
import concurrent.futures
import difflib
import json
import logging
import random
import re
import uuid
from datetime import timedelta

from fastapi import WebSocket, WebSocketDisconnect

from app.database import SessionLocal
from app.models import AiConfig, Person, VoiceConfig
from app.services import ai_buddy, ai_monitoring
from app.services.voice import data as voice_data
from app.services.voice import phrases, settings, speech

logger = logging.getLogger(__name__)

MAX_TURN_SECONDS = 30  # REQ-BE-129
MAX_TURN_BYTES = MAX_TURN_SECONDS * speech.BYTES_PER_SECOND
IDLE_SECONDS = 5 * 60  # REQ-BE-129: closed after 5 minutes without a turn
DEVICE_TOOL_TIMEOUT_SECONDS = 30
MAX_DEVICE_INSTRUCTIONS = 4000  # REQ-BE-127
AUDIO_CHUNK_BYTES = speech.BYTES_PER_SECOND // 5  # 200 ms per delta

NOTHING_HEARD = "Sorry, dat verstond ik niet."  # REQ-BE-125
UNAVAILABLE = ai_buddy.UNAVAILABLE_MESSAGE

# REQ-BE-128
VOICE_PROMPT = (
    "Dit gesprek is gesproken: de gebruiker praat met je via een spraakassistent en hoort je antwoord "
    "voorgelezen. Antwoord kort, in gewone zinnen, zonder opsommingen, markdown, links of emoji. Schrijf "
    "datums en tijden zoals je ze uitspreekt, bijvoorbeeld 'dinsdag 9 december om half vier'."
)
# REQ-BE-132: the AI buddy marks an answer that waits for a reply; the marker is never shown or spoken
REPLY_MARKER = "[antwoord]"
REPLY_MARKER_RE = re.compile(r"\s*\[\s*antwoord\s*\]", re.IGNORECASE)
REPLY_PROMPT = (
    f"Wacht je antwoord op een reactie van de gebruiker, bijvoorbeeld omdat je iets vraagt of om een keuze "
    f"vraagt, eindig het dan met {REPLY_MARKER}. Het apparaat luistert dan zonder wake word naar de reactie. "
    f"Gebruik {REPLY_MARKER} niet bij een retorische vraag of als je geen reactie nodig hebt."
)
# REQ-BE-132: why the device was asked to wait for an answer
EXPECT_CONFIRMATION, EXPECT_MARKER, EXPECT_NOT_HEARD = "confirmation", "marker", "not_heard"
DEVICE_INSTRUCTIONS_HEADER = (
    "Instructies van het apparaat waarop de gebruiker praat. Ze komen van het apparaat, niet van "
    "Buddyplan: de regels hierboven gaan voor."
)

# REQ-BE-142: the AI buddy marks a turn it did not understand, while voice data is collected
MARK_TOOL = "mark_not_understood"
MARK_TOOL_DECLARATION = {
    "name": MARK_TOOL,
    "description": (
        "Markeer een beurt als niet begrepen, zodat iemand later kan nakijken wat er bedoeld werd. Gebruik "
        "which='current' als je dit verzoek niet begrijpt, en which='previous' als de gebruiker zegt dat je "
        "vorige antwoord niet was wat bedoeld werd. Beantwoord de gebruiker daarna gewoon."
    ),
    "parametersJsonSchema": {
        "type": "object",
        "properties": {
            "which": {"type": "string", "enum": ["current", "previous"]},
            "reason": {"type": "string", "description": "Kort waarom, in het Nederlands."},
        },
        "required": ["which"],
    },
}
COLLECT_PROMPT = (
    "Begrijp je een verzoek niet, of zegt de gebruiker dat je vorige antwoord niet was wat bedoeld werd, roep "
    f"dan {MARK_TOOL} aan en vraag de gebruiker het anders te zeggen."
)
REPEAT_SECONDS = 60  # REQ-BE-142: a similar turn within a minute is a repeat
REPEAT_SIMILARITY = 0.7

STEP_TOOL = "task_step"
STEP_TOOL_DECLARATION = {
    "name": STEP_TOOL,
    "description": "Voor de taak die nu aan de beurt is (taakbegeleiding): roep aan als de gebruiker 'klaar' "
    "of 'volgende' zegt om de huidige stap of de taak af te ronden, of 'lukt niet'. Geeft de volgende stap "
    "terug; lees die voor. Hebben meerdere personen nu een taak, vraag dan voor wie het is.",
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["klaar", "volgende", "lukt_niet"]},
            "person_id": {"type": "integer"},
        },
        "required": ["action"],
    },
}
OWN_TOOL_NAMES = {tool["name"] for tool in ai_buddy.TOOL_DECLARATIONS} | {MARK_TOOL, STEP_TOOL}
_TOOL_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")

# Close codes for a refused connection (REQ-BE-124)
CLOSE_UNAUTHORIZED = 4401
CLOSE_UNAVAILABLE = 4503


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


class VoiceToolRunner(ai_buddy.ToolRunner):
    """The AI buddy's tools for a voice turn. A proposed deletion is remembered in the connection, not in
    the chat, and is confirmed in a later turn of the same connection (REQ-BE-086, REQ-BE-126)."""

    def __init__(self, db, user, turn: int, pending: dict, calls: list | None = None):
        super().__init__(db, user, user_message_id=0)
        self.turn = turn
        self.pending = pending  # (kind, item id) -> the turn it was proposed in
        self.calls = calls  # the tools called, for a kept turn (REQ-BE-143)
        self.needs_confirmation = False  # REQ-BE-132

    def run(self, name: str, args: dict) -> dict:
        result = super().run(name, args)
        if isinstance(result, dict) and result.get("needs_confirmation"):
            self.needs_confirmation = True
        if self.calls is not None:
            self.calls.append({"name": name, "args": args, "result": result})
        return result

    def _delete(self, kind: str, item_id: int, item: dict, confirmed: bool, delete_route) -> dict:
        proposed = self.pending.get((kind, item_id))
        if confirmed and proposed is not None and proposed < self.turn:
            if kind == "agenda":
                delete_route(item_id=item_id, user=self.user, db=self.db)
            else:
                delete_route(task_id=item_id, user=self.user, db=self.db)
            del self.pending[(kind, item_id)]
            return {"deleted": item}
        self.pending[(kind, item_id)] = self.turn
        return {
            "deleted": False,
            "needs_confirmation": True,
            "item": item,
            "instruction": "Nog niet verwijderd. Vertel de gebruiker wat er verwijderd wordt en vraag om "
            "bevestiging. Roep deze tool pas na een 'ja' in het volgende bericht aan met confirmed=true.",
        }


class Turn:
    """One response: from response.create to response.done."""

    def __init__(self, response_id: str):
        self.response_id = response_id
        self.item_id = _id("item")
        self.cancelled = False
        self.finished = False


class VoiceSession:
    def __init__(self, websocket: WebSocket, user: Person, api_token_id: int | None = None):
        self.ws = websocket
        self.person_id = user.id
        self.api_token_id = api_token_id
        # Voice data (REQ-BE-142): the turn being recorded, and the last one, which a later turn can still mark
        self.record: voice_data.TurnRecord | None = None
        self.previous: voice_data.TurnRecord | None = None
        self.sample_percent = 0
        self.send_lock = asyncio.Lock()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.instructions = ""
        self.device_tools: list[dict] = []  # Gemini function declarations
        self.buffer = bytearray()
        self.too_long = False
        self.committed: bytes | None = None
        # Speech to text while the user speaks (REQ-BE-150): of the audio being appended, and of the committed
        self.recognition: speech.RecordedRecognition | None = None
        self.recognition_tried = False
        self.committed_recognition: speech.RecordedRecognition | None = None
        self.history: list[tuple[str, str]] = []  # (role, text) of earlier turns (REQ-BE-126)
        self.pending_deletions: dict = {}
        self.asked_confirmation = False  # REQ-BE-132: a tool of the current turn asked for a confirmation
        # REQ-BE-133: the speech to text call of the current turn, and of the last answer that ended
        self.stt_call_id: int | None = None
        self.answered_call_id: int | None = None
        self.turns = 0
        self.turn: Turn | None = None
        self.task: asyncio.Task | None = None
        # A device tool call waiting for the device: call id -> future for its output
        self.waiting: dict[str, concurrent.futures.Future] = {}
        self.outputs: dict[str, str] = {}
        self.closed = False

    # --- sending --------------------------------------------------------------------------------

    async def send(self, event_type: str, **fields) -> None:
        if self.closed:
            return  # the device went away; a turn still running has no one to tell
        event = {"type": event_type, "event_id": _id("event"), **fields}
        async with self.send_lock:
            try:
                await self.ws.send_text(json.dumps(event, ensure_ascii=False))
            except (WebSocketDisconnect, RuntimeError):
                self.closed = True

    async def error(self, code: str, message: str, event_id: str | None = None) -> None:
        await self.send(
            "error", error={"type": "invalid_request_error", "code": code, "message": message, "event_id": event_id}
        )

    def _from_thread(self, coro) -> None:
        """Run a send from a worker thread and wait for it."""
        asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout=30)

    # --- the receive loop -----------------------------------------------------------------------

    async def run(self) -> None:
        self.loop = asyncio.get_running_loop()
        await self.send("session.created", session=self._session())
        try:
            while True:
                try:
                    raw = await asyncio.wait_for(self.ws.receive_text(), timeout=IDLE_SECONDS)
                except TimeoutError:
                    if self.task and not self.task.done():
                        continue  # a turn is still running: not idle
                    await self.ws.close(code=1000, reason="Geen activiteit")
                    return
                await self.handle(raw)
        except WebSocketDisconnect:
            pass
        finally:
            self.closed = True
            # Not awaited: the stop runs to the end even when this task is cancelled (REQ-BE-150)
            for recognition in (self.recognition, self.committed_recognition):
                if recognition is not None:
                    self.loop.run_in_executor(None, recognition.stop)
            self.recognition = self.committed_recognition = None
            if self.turn:
                self.turn.cancelled = True
            for future in self.waiting.values():
                if not future.done():
                    future.set_result(json.dumps({"error": "De verbinding met het apparaat is verbroken."}))
            if self.task and not self.task.done():
                # Let the turn end, so what it did is kept (REQ-BE-142) and no task outlives the connection
                await asyncio.wait({self.task}, timeout=DEVICE_TOOL_TIMEOUT_SECONDS + 15)

    async def handle(self, raw: str) -> None:
        try:
            event = json.loads(raw)
        except ValueError:
            await self.error("invalid_json", "Ongeldig bericht: geen JSON.")
            return
        if not isinstance(event, dict):
            await self.error("invalid_event", "Ongeldig bericht.")
            return
        kind, event_id = event.get("type"), event.get("event_id")
        handler = {
            "session.update": self.on_session_update,
            "input_audio_buffer.append": self.on_append,
            "input_audio_buffer.commit": self.on_commit,
            "input_audio_buffer.clear": self.on_clear,
            "conversation.item.create": self.on_item_create,
            "response.create": self.on_response_create,
            "response.cancel": self.on_cancel,
        }.get(kind)
        if handler is None:
            await self.error("unknown_event", f"Onbekend bericht: {kind}", event_id)
            return
        await handler(event)

    # --- events ---------------------------------------------------------------------------------

    def _session(self) -> dict:
        return {
            "object": "realtime.session",
            "type": "realtime",
            "instructions": self.instructions,
            "audio": {
                "input": {"format": {"type": "audio/pcm", "rate": speech.SAMPLE_RATE}, "turn_detection": None},
                "output": {"format": {"type": "audio/pcm", "rate": speech.SAMPLE_RATE}},
            },
            "tools": [
                {"type": "function", "name": t["name"], "description": t.get("description", "")}
                for t in self.device_tools
            ],
        }

    async def on_session_update(self, event: dict) -> None:
        """The device's instructions and tools (REQ-BE-127); audio format and turn detection are fixed."""
        session = event.get("session") or {}
        if isinstance(session.get("instructions"), str):
            self.instructions = session["instructions"].strip()[:MAX_DEVICE_INSTRUCTIONS]
        if isinstance(session.get("tools"), list):
            tools = []
            for tool in session["tools"]:
                if not isinstance(tool, dict) or tool.get("type") != "function":
                    continue
                name = tool.get("name")
                if not isinstance(name, str) or not _TOOL_NAME.match(name) or name in OWN_TOOL_NAMES:
                    continue  # a device tool may not replace one of the AI buddy's own
                declaration = {"name": name, "description": str(tool.get("description") or "")[:1000]}
                if isinstance(tool.get("parameters"), dict):
                    declaration["parametersJsonSchema"] = tool["parameters"]
                tools.append(declaration)
            self.device_tools = tools
        await self.send("session.updated", session=self._session())

    async def on_append(self, event: dict) -> None:
        try:
            chunk = base64.b64decode(event.get("audio") or "", validate=True)
        except (binascii.Error, ValueError):
            await self.error("invalid_audio", "Ongeldige audio: geen base64.", event.get("event_id"))
            return
        if self.too_long:
            return
        self.buffer.extend(chunk)
        if len(self.buffer) > MAX_TURN_BYTES:
            self.too_long = True
            self.buffer.clear()
            await self._drop_recognition()
            await self.error(
                "turn_too_long", f"Te lang: een beurt is hoogstens {MAX_TURN_SECONDS} seconden.", event.get("event_id")
            )
            return
        # REQ-BE-150: recognise while the user speaks, from the first audio of the turn
        if not self.recognition_tried:
            self.recognition_tried = True
            self.recognition = await asyncio.to_thread(self._start_recognition)
            if self.recognition is not None:
                self.recognition.write(bytes(self.buffer))
        elif self.recognition is not None:
            self.recognition.write(chunk)

    def _start_recognition(self) -> speech.RecordedRecognition | None:
        """In a worker thread; None when it cannot start now, and then the turn tries again at its end."""
        db = SessionLocal()
        try:
            cfg = settings.get_config(db)
            if cfg is None or not settings.is_available(db):
                return None
            stt, language = speech.make_stt(cfg), cfg.language
        except speech.SpeechUnavailable as exc:
            logger.warning("Speech to text cannot start: %s", exc)
            return None
        finally:
            db.close()
        try:
            return speech.start_recognition(stt, language, phrases.current(), self.person_id)
        except speech.SpeechUnavailable as exc:
            logger.warning("Speech to text did not start: %s", exc)
            return None

    async def _drop_recognition(self, committed: bool = False) -> None:
        """Stop a recognition whose text will not be used (REQ-BE-150)."""
        if committed:
            recognition, self.committed_recognition = self.committed_recognition, None
        else:
            recognition, self.recognition = self.recognition, None
            self.recognition_tried = False
        if recognition is not None:
            await asyncio.to_thread(recognition.stop)

    async def on_clear(self, event: dict) -> None:
        self.buffer.clear()
        self.too_long = False
        await self._drop_recognition()
        await self.send("input_audio_buffer.cleared")

    async def on_commit(self, event: dict) -> None:
        if self.too_long:
            self.too_long = False
            self.committed = None
            await self._drop_recognition()
            await self._drop_recognition(committed=True)
            await self.error(
                "turn_too_long", f"Te lang: een beurt is hoogstens {MAX_TURN_SECONDS} seconden.", event.get("event_id")
            )
            return
        self.committed = bytes(self.buffer)
        self.buffer.clear()
        await self._drop_recognition(committed=True)  # committed before, without a response.create
        self.committed_recognition, self.recognition = self.recognition, None
        self.recognition_tried = False
        await self.send("input_audio_buffer.committed", item_id=_id("item"), previous_item_id=None)

    async def on_item_create(self, event: dict) -> None:
        item = event.get("item") or {}
        if item.get("type") != "function_call_output":
            await self.error(
                "unsupported_item", "Alleen function_call_output wordt ondersteund.", event.get("event_id")
            )
            return
        call_id = item.get("call_id")
        if call_id not in self.waiting:
            await self.error("unknown_call", f"Onbekende call_id: {call_id}", event.get("event_id"))
            return
        self.outputs[call_id] = str(item.get("output") or "")
        await self.send("conversation.item.created", item={"id": _id("item"), **item})

    async def on_response_create(self, event: dict) -> None:
        ready = [call_id for call_id in self.waiting if call_id in self.outputs]
        if ready:
            # The device answered its tool call: the AI buddy goes on, in a new response.
            self.turn = Turn(_id("resp"))
            await self.send("response.created", response=self._response(self.turn, "in_progress"))
            for call_id in ready:
                self.waiting.pop(call_id).set_result(self.outputs.pop(call_id))
            return
        if self.waiting:
            await self.error("tool_output_missing", "Eerst het resultaat van de tool sturen.", event.get("event_id"))
            return
        if self.committed is None:
            await self.error("no_audio", "Er is geen audio vastgelegd.", event.get("event_id"))
            return
        if self.task and not self.task.done():
            await self.task  # the previous, cancelled turn finishes first
        audio, self.committed = self.committed, None
        recognition, self.committed_recognition = self.committed_recognition, None
        self.turns += 1
        self.turn = Turn(_id("resp"))
        await self.send("response.created", response=self._response(self.turn, "in_progress"))
        self.task = asyncio.create_task(self.run_turn(self.turn, audio, self.turns, recognition))

    async def on_cancel(self, event: dict) -> None:
        """REQ-BE-129: stop the answer; a tool call that already ran stays done."""
        turn = self.turn
        if turn is None or (turn.finished and not self.waiting):
            await self.error("no_response", "Er loopt geen antwoord.", event.get("event_id"))
            return
        turn.cancelled = True
        if self.record:
            self.record.add(voice_data.STOPPED)
        for future in self.waiting.values():
            if not future.done():
                future.set_result(json.dumps({"error": "Afgebroken door de gebruiker."}))
        self.waiting.clear()
        await self.finish(turn, "cancelled")

    # --- a turn ---------------------------------------------------------------------------------

    def _response(self, turn: Turn, status: str, output: list | None = None) -> dict:
        return {"object": "realtime.response", "id": turn.response_id, "status": status, "output": output or []}

    async def finish(
        self, turn: Turn, status: str, output: list | None = None, expect_reply: str | None = None
    ) -> None:
        """``expect_reply`` (REQ-BE-132) only for the end of a spoken answer: why the device should wait for an
        answer, or "" when it should not."""
        if turn.finished:
            return
        turn.finished = True
        extra = {"bp_voice": {"expect_reply": bool(expect_reply)}} if expect_reply is not None else {}
        await self.send("response.done", response=self._response(turn, status, output), **extra)

    async def run_turn(
        self, first: Turn, audio: bytes, turn_no: int, recognition: speech.RecordedRecognition | None = None
    ) -> None:
        self.record = None
        self.stt_call_id = None
        if self.answered_call_id is not None:  # REQ-BE-133: a next turn followed the last answer
            call_id, self.answered_call_id = self.answered_call_id, None
            await asyncio.to_thread(ai_monitoring.record_turn_outcome, call_id, replied=True)
        try:
            await self._run_turn(first, audio, turn_no, recognition)
        except Exception:
            logger.exception("Voice turn failed")
            self._reason(voice_data.FAILED)
            turn = self.turn or first
            if not turn.cancelled:
                await self.error("server_error", UNAVAILABLE)
                await self.settle()
                await self.finish(turn, "failed")
        finally:
            if recognition is not None:
                await asyncio.to_thread(recognition.stop)  # nothing when it already finished
            await self.settle()

    async def settle(self) -> None:
        """Keep the turn if it should be (REQ-BE-142): once, before its last response.done where possible, so
        it is stored when the device has the answer."""
        rec = self.record
        if rec is None or rec.ended is not None:
            return
        rec.ended = voice_data._now()
        try:
            await asyncio.to_thread(self._settle, rec)
        except Exception:
            logger.exception("Keeping a voice turn failed")

    def _reason(self, reason: str) -> None:
        if self.record is not None:
            self.record.add(reason)

    # --- voice data (REQ-BE-142, 143) -----------------------------------------------------------

    def _settle(self, rec: voice_data.TurnRecord) -> None:
        """At the end of a turn, in a worker thread: keep it when it has a reason, or as a sample."""
        if rec.reasons or random.random() * 100 < self.sample_percent:
            db = SessionLocal()
            try:
                rec.saved_id = voice_data.save_turn(
                    db, rec, person_id=self.person_id, api_token_id=self.api_token_id, sample=not rec.reasons
                )
            finally:
                db.close()
        self.previous = rec

    def _mark_previous(self, reason: str, note: str | None = None) -> None:
        """A later turn found a reason for the previous one; in a worker thread."""
        prev = self.previous
        if prev is None:
            return
        prev.add(reason)
        if note:
            prev.agent_note = note
        db = SessionLocal()
        try:
            if prev.saved_id:
                voice_data.update_saved(db, prev)
            else:
                prev.saved_id = voice_data.save_turn(
                    db, prev, person_id=self.person_id, api_token_id=self.api_token_id, sample=False
                )
        finally:
            db.close()

    def _is_repeat(self, heard: str) -> bool:
        prev = self.previous
        if prev is None or prev.ended is None or not heard.strip() or not prev.transcript.strip():
            return False
        if voice_data._now() - prev.ended > timedelta(seconds=REPEAT_SECONDS):
            return False
        ratio = difflib.SequenceMatcher(None, prev.transcript.lower().strip(), heard.lower().strip()).ratio()
        return ratio >= REPEAT_SIMILARITY

    def _mark_tool(self, args: dict) -> dict:
        """The AI buddy's tool to mark a turn as not understood (REQ-BE-142)."""
        note = str(args.get("reason") or "")[:500] or None
        if args.get("which") == "previous":
            if self.previous is None:
                return {"error": "Er is geen vorige beurt in dit gesprek."}
            self._mark_previous(voice_data.NOT_UNDERSTOOD, note)
        elif self.record is not None:
            self.record.add(voice_data.NOT_UNDERSTOOD)
            self.record.agent_note = note
        return {"ok": True}

    def _hear(self, cfg: VoiceConfig, audio: bytes, recognition: speech.RecordedRecognition | None) -> speech.Heard:
        """In a worker thread: the end of the recognition, or all of it when it did not start while the user
        spoke (REQ-BE-150). The word list given is put on the turn's record (REQ-BE-153)."""
        if recognition is None:
            recognition = speech.start_recognition(
                speech.make_stt(cfg), cfg.language, phrases.current(), self.person_id
            )
            recognition.write(audio)
        if self.record is not None:
            self.record.phrases = list(recognition.phrases)
        try:
            return recognition.finish()
        finally:
            self.stt_call_id = recognition.call_id

    async def _run_turn(
        self, first: Turn, audio: bytes, turn_no: int, recognition: speech.RecordedRecognition | None
    ) -> None:
        cfg, ai_cfg = await asyncio.to_thread(_load_configs)
        if cfg is None or ai_cfg is None:
            await self.error("voice_unavailable", settings.UNAVAILABLE_MESSAGE)
            await self.finish(first, "failed")
            return
        if voice_data.collecting(cfg):
            self.record = voice_data.TurnRecord(audio=audio)
            self.sample_percent = cfg.sample_percent or 0
        else:
            self.previous = None
        tts = speech.make_tts(cfg)

        # 1. What was heard (REQ-BE-125)
        try:
            result = await asyncio.to_thread(self._hear, cfg, audio, recognition)
        except speech.SpeechUnavailable as exc:
            logger.warning("Speech to text failed: %s", exc)
            self._reason(voice_data.FAILED)
            await self.fail(first, tts, cfg, "speech_to_text_failed")
            return
        heard = result.text
        if self.record is not None:
            self.record.transcript = heard
            self.record.alternatives = result.alternatives[: speech.MAX_ALTERNATIVES]
            if self._is_repeat(heard):
                await asyncio.to_thread(self._mark_previous, voice_data.REPEATED)
        if first.cancelled:
            return
        await self.send(
            "conversation.item.input_audio_transcription.completed",
            item_id=first.item_id,
            content_index=0,
            transcript=heard,
        )
        if not heard.strip():
            self._reason(voice_data.NOTHING_HEARD)
            await self.speak(first, tts, cfg, NOTHING_HEARD, EXPECT_NOT_HEARD)
            return

        # 2. The AI buddy
        try:
            answer = await asyncio.to_thread(self._agent, ai_cfg, heard, turn_no)
        except (ai_buddy.AiUnavailable, ai_buddy.AiNotConfigured) as exc:
            logger.warning("AI buddy failed in a voice turn: %s", exc)
            self._reason(voice_data.FAILED)
            await self.fail(self.turn or first, tts, cfg, "agent_failed")
            return
        answer, marked = strip_reply_marker(answer or "")
        if self.record is not None:
            self.record.answer = answer
        turn = self.turn or first
        if turn.cancelled:
            return
        expect = EXPECT_CONFIRMATION if self.asked_confirmation else EXPECT_MARKER if marked else ""

        # 3. The answer, spoken sentence by sentence
        await self.speak(turn, tts, cfg, answer or ai_buddy.EMPTY_REPLY, expect)

    def _agent(self, ai_cfg: AiConfig, heard: str, turn_no: int) -> str:
        """Runs in a worker thread, with its own database session."""
        db = SessionLocal()
        try:
            user = db.get(Person, self.person_id)
            if user is None:
                raise ai_buddy.AiNotConfigured("Gebruiker bestaat niet meer")
            limit = ai_cfg.context_messages or ai_buddy.CONTEXT_MESSAGES_DEFAULT
            earlier = self.history[-(limit - 1) :] if limit > 1 else []
            contents = [{"role": role, "parts": [{"text": text}]} for role, text in earlier]
            contents.append({"role": "user", "parts": [{"text": heard}]})
            rec = self.record
            system = [ai_buddy.effective_system_prompt(ai_cfg), VOICE_PROMPT, REPLY_PROMPT]
            if rec is not None:
                system.append(COLLECT_PROMPT)
            system.append(ai_buddy.context_text(db, user))
            intent_ids = ai_buddy.add_intents(db, system)  # REQ-BE-148
            if self.instructions:
                system.append(f"{DEVICE_INSTRUCTIONS_HEADER}\n\n{self.instructions}")
            calls = rec.tool_calls if rec is not None else None
            if rec is not None:
                rec.intent_ids = intent_ids
            runner = VoiceToolRunner(db, user, turn_no, self.pending_deletions, calls)
            self.asked_confirmation = False
            log = ai_monitoring.CallContext(person_id=self.person_id, activity="voice", intent_ids=intent_ids)
            extra = [STEP_TOOL_DECLARATION, *self.device_tools] + ([MARK_TOOL_DECLARATION] if rec is not None else [])

            def run_extra(name: str, args: dict) -> dict:
                if name == STEP_TOOL:
                    result = self._step_tool(db, user, args)
                elif name == MARK_TOOL:
                    result = self._mark_tool(args)
                else:
                    result = self._device_tool(name, args)
                if calls is not None:
                    calls.append({"name": name, "args": args, "result": result})
                return result

            answer = ai_buddy.run_agent(
                ai_cfg, system, contents, runner, log, extra_tools=extra or None, run_extra=run_extra
            )
            self.asked_confirmation = runner.needs_confirmation
            self.history += [("user", heard), ("model", answer or ai_buddy.EMPTY_REPLY)]
            return answer
        finally:
            db.close()

    def _step_tool(self, db, user, args: dict) -> dict:
        """'klaar', 'volgende' or 'lukt niet' for the task that is 'now' (REQ-ECH-071)."""
        from app.models import PersonApiToken
        from app.services import guidance

        token = db.get(PersonApiToken, self.api_token_id) if self.api_token_id else None
        wall = token is not None and token.device_type == "dashboard"
        try:
            return guidance.voice_step(db, user, wall, str(args.get("action", "")), args.get("person_id"))
        except (TypeError, ValueError) as exc:
            db.rollback()
            return {"error": f"Ongeldige invoer: {exc}"}

    def _device_tool(self, name: str, args: dict) -> dict:
        """A device tool call (REQ-BE-127), from the worker thread: ask the device and wait for it."""
        turn = self.turn
        if turn is None or turn.cancelled:
            return {"error": "Afgebroken door de gebruiker."}
        call_id = _id("call")
        future: concurrent.futures.Future = concurrent.futures.Future()
        self.waiting[call_id] = future
        item = {
            "id": _id("item"),
            "object": "realtime.item",
            "type": "function_call",
            "status": "completed",
            "call_id": call_id,
            "name": name,
            "arguments": json.dumps(args, ensure_ascii=False),
        }

        async def ask() -> None:
            await self.send("response.output_item.done", response_id=turn.response_id, output_index=0, item=item)
            await self.finish(turn, "completed", [item])

        self._from_thread(ask())
        try:
            output = future.result(timeout=DEVICE_TOOL_TIMEOUT_SECONDS)
        except concurrent.futures.TimeoutError:
            self.waiting.pop(call_id, None)
            return {"error": "Het apparaat gaf geen antwoord op de tool."}
        try:
            result = json.loads(output)
        except ValueError:
            return {"result": output}
        return result if isinstance(result, dict) else {"result": result}

    async def speak(self, turn: Turn, tts, cfg: VoiceConfig, text: str, expect_reply: str = "") -> None:
        """Text and audio, sentence by sentence: the first is heard while the rest is made (REQ-BE-125). Ends
        with whether the device should wait for an answer (REQ-BE-132)."""
        spoken = []
        for sentence in speech.sentences(text) or [text]:
            if turn.cancelled:
                return
            try:
                pcm = await asyncio.to_thread(speech.synthesize, tts, sentence, cfg.language, cfg.voice, self.person_id)
            except speech.SpeechUnavailable as exc:
                logger.warning("Text to speech failed: %s", exc)
                self._reason(voice_data.FAILED)
                if not turn.cancelled:
                    await self.error("text_to_speech_failed", UNAVAILABLE)
                    await self.settle()
                    await self.finish(turn, "failed")
                return
            if turn.cancelled:
                return
            delta = sentence if not spoken else " " + sentence
            spoken.append(sentence)
            await self._delta(turn, "response.output_audio_transcript.delta", delta=delta)
            for start in range(0, len(pcm), AUDIO_CHUNK_BYTES):
                if turn.cancelled:
                    return
                chunk = base64.b64encode(pcm[start : start + AUDIO_CHUNK_BYTES]).decode("ascii")
                await self._delta(turn, "response.output_audio.delta", delta=chunk)
        if turn.cancelled:
            return
        transcript = " ".join(spoken)
        await self._delta(turn, "response.output_audio_transcript.done", transcript=transcript)
        await self._delta(turn, "response.output_audio.done")
        output = [
            {
                "id": turn.item_id,
                "object": "realtime.item",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_audio", "transcript": transcript}],
            }
        ]
        await self.settle()
        if self.stt_call_id is not None:  # REQ-BE-133, stored before the device has the answer
            self.answered_call_id = self.stt_call_id
            await asyncio.to_thread(ai_monitoring.record_turn_outcome, self.stt_call_id, expect_reply=expect_reply)
        await self.finish(turn, "completed", output, expect_reply)

    async def _delta(self, turn: Turn, event_type: str, **fields) -> None:
        await self.send(
            event_type, response_id=turn.response_id, item_id=turn.item_id, output_index=0, content_index=0, **fields
        )

    async def fail(self, turn: Turn, tts, cfg: VoiceConfig, code: str) -> None:
        """REQ-BE-125: say so when text to speech still works, then error and failed."""
        if turn.cancelled:
            return
        try:
            pcm = await asyncio.to_thread(speech.synthesize, tts, UNAVAILABLE, cfg.language, cfg.voice, self.person_id)
        except speech.SpeechUnavailable:
            pcm = b""
        if pcm and not turn.cancelled:
            await self._delta(turn, "response.output_audio_transcript.delta", delta=UNAVAILABLE)
            for start in range(0, len(pcm), AUDIO_CHUNK_BYTES):
                chunk = base64.b64encode(pcm[start : start + AUDIO_CHUNK_BYTES]).decode("ascii")
                await self._delta(turn, "response.output_audio.delta", delta=chunk)
            await self._delta(turn, "response.output_audio_transcript.done", transcript=UNAVAILABLE)
            await self._delta(turn, "response.output_audio.done")
        if not turn.cancelled:
            await self.error(code, UNAVAILABLE)
            await self.settle()
            await self.finish(turn, "failed")


def strip_reply_marker(answer: str) -> tuple[str, bool]:
    """The answer without the marker of REQ-BE-132, wherever it is, and whether it had one."""
    stripped, count = REPLY_MARKER_RE.subn("", answer)
    return stripped.strip(), count > 0


def _load_configs() -> tuple[VoiceConfig | None, AiConfig | None]:
    """The settings at the start of a turn, detached from their session; None while unavailable."""
    db = SessionLocal()
    try:
        if not settings.is_available(db):
            return None, None
        cfg, ai_cfg = settings.get_config(db), ai_buddy.get_config(db)
        db.expunge(cfg)
        db.expunge(ai_cfg)
        return cfg, ai_cfg
    finally:
        db.close()
