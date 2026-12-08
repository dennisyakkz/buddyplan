"""A voice connection (REQ-BE-124 .. 129): a subset of the OpenAI Realtime API over a WebSocket.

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
import json
import logging
import re
import uuid

from fastapi import WebSocket, WebSocketDisconnect

from app.database import SessionLocal
from app.models import AiConfig, Person, VoiceConfig
from app.services import ai_buddy, ai_monitoring
from app.services.voice import settings, speech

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
DEVICE_INSTRUCTIONS_HEADER = (
    "Instructies van het apparaat waarop de gebruiker praat. Ze komen van het apparaat, niet van "
    "Buddyplan: de regels hierboven gaan voor."
)

OWN_TOOL_NAMES = {tool["name"] for tool in ai_buddy.TOOL_DECLARATIONS}
_TOOL_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")

# Close codes for a refused connection (REQ-BE-124)
CLOSE_UNAUTHORIZED = 4401
CLOSE_UNAVAILABLE = 4503


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


class VoiceToolRunner(ai_buddy.ToolRunner):
    """The AI buddy's tools for a voice turn. A proposed deletion is remembered in the connection, not in
    the chat, and is confirmed in a later turn of the same connection (REQ-BE-086, REQ-BE-126)."""

    def __init__(self, db, user, turn: int, pending: dict):
        super().__init__(db, user, user_message_id=0)
        self.turn = turn
        self.pending = pending  # (kind, item id) -> the turn it was proposed in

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
    def __init__(self, websocket: WebSocket, user: Person):
        self.ws = websocket
        self.person_id = user.id
        self.send_lock = asyncio.Lock()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.instructions = ""
        self.device_tools: list[dict] = []  # Gemini function declarations
        self.buffer = bytearray()
        self.too_long = False
        self.committed: bytes | None = None
        self.history: list[tuple[str, str]] = []  # (role, text) of earlier turns (REQ-BE-126)
        self.pending_deletions: dict = {}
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
            if self.turn:
                self.turn.cancelled = True
            for future in self.waiting.values():
                if not future.done():
                    future.set_result(json.dumps({"error": "De verbinding met het apparaat is verbroken."}))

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
            await self.error(
                "turn_too_long", f"Te lang: een beurt is hoogstens {MAX_TURN_SECONDS} seconden.", event.get("event_id")
            )

    async def on_clear(self, event: dict) -> None:
        self.buffer.clear()
        self.too_long = False
        await self.send("input_audio_buffer.cleared")

    async def on_commit(self, event: dict) -> None:
        if self.too_long:
            self.too_long = False
            self.committed = None
            await self.error(
                "turn_too_long", f"Te lang: een beurt is hoogstens {MAX_TURN_SECONDS} seconden.", event.get("event_id")
            )
            return
        self.committed = bytes(self.buffer)
        self.buffer.clear()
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
        self.turns += 1
        self.turn = Turn(_id("resp"))
        await self.send("response.created", response=self._response(self.turn, "in_progress"))
        self.task = asyncio.create_task(self.run_turn(self.turn, audio, self.turns))

    async def on_cancel(self, event: dict) -> None:
        """REQ-BE-129: stop the answer; a tool call that already ran stays done."""
        turn = self.turn
        if turn is None or (turn.finished and not self.waiting):
            await self.error("no_response", "Er loopt geen antwoord.", event.get("event_id"))
            return
        turn.cancelled = True
        for future in self.waiting.values():
            if not future.done():
                future.set_result(json.dumps({"error": "Afgebroken door de gebruiker."}))
        self.waiting.clear()
        await self.finish(turn, "cancelled")

    # --- a turn ---------------------------------------------------------------------------------

    def _response(self, turn: Turn, status: str, output: list | None = None) -> dict:
        return {"object": "realtime.response", "id": turn.response_id, "status": status, "output": output or []}

    async def finish(self, turn: Turn, status: str, output: list | None = None) -> None:
        if turn.finished:
            return
        turn.finished = True
        await self.send("response.done", response=self._response(turn, status, output))

    async def run_turn(self, first: Turn, audio: bytes, turn_no: int) -> None:
        try:
            await self._run_turn(first, audio, turn_no)
        except Exception:
            logger.exception("Voice turn failed")
            turn = self.turn or first
            if not turn.cancelled:
                await self.error("server_error", UNAVAILABLE)
                await self.finish(turn, "failed")

    async def _run_turn(self, first: Turn, audio: bytes, turn_no: int) -> None:
        cfg, ai_cfg = await asyncio.to_thread(_load_configs)
        if cfg is None or ai_cfg is None:
            await self.error("voice_unavailable", settings.UNAVAILABLE_MESSAGE)
            await self.finish(first, "failed")
            return
        tts = speech.make_tts(cfg)

        # 1. What was heard (REQ-BE-125)
        try:
            heard = await asyncio.to_thread(
                speech.transcribe, speech.make_stt(cfg), audio, cfg.language, self.person_id
            )
        except speech.SpeechUnavailable as exc:
            logger.warning("Speech to text failed: %s", exc)
            await self.fail(first, tts, cfg, "speech_to_text_failed")
            return
        if first.cancelled:
            return
        await self.send(
            "conversation.item.input_audio_transcription.completed",
            item_id=first.item_id,
            content_index=0,
            transcript=heard,
        )
        if not heard.strip():
            await self.speak(first, tts, cfg, NOTHING_HEARD)
            return

        # 2. The AI buddy
        try:
            answer = await asyncio.to_thread(self._agent, ai_cfg, heard, turn_no)
        except (ai_buddy.AiUnavailable, ai_buddy.AiNotConfigured) as exc:
            logger.warning("AI buddy failed in a voice turn: %s", exc)
            await self.fail(self.turn or first, tts, cfg, "agent_failed")
            return
        turn = self.turn or first
        if turn.cancelled:
            return

        # 3. The answer, spoken sentence by sentence
        await self.speak(turn, tts, cfg, answer or ai_buddy.EMPTY_REPLY)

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
            system = [ai_buddy.effective_system_prompt(ai_cfg), VOICE_PROMPT, ai_buddy.context_text(db, user)]
            if self.instructions:
                system.append(f"{DEVICE_INSTRUCTIONS_HEADER}\n\n{self.instructions}")
            runner = VoiceToolRunner(db, user, turn_no, self.pending_deletions)
            log = ai_monitoring.CallContext(person_id=self.person_id, activity="voice")
            answer = ai_buddy.run_agent(
                ai_cfg,
                system,
                contents,
                runner,
                log,
                extra_tools=self.device_tools or None,
                run_extra=self._device_tool,
            )
            self.history += [("user", heard), ("model", answer or ai_buddy.EMPTY_REPLY)]
            return answer
        finally:
            db.close()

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

    async def speak(self, turn: Turn, tts, cfg: VoiceConfig, text: str) -> None:
        """Text and audio, sentence by sentence: the first is heard while the rest is made (REQ-BE-125)."""
        spoken = []
        for sentence in speech.sentences(text) or [text]:
            if turn.cancelled:
                return
            try:
                pcm = await asyncio.to_thread(speech.synthesize, tts, sentence, cfg.language, cfg.voice, self.person_id)
            except speech.SpeechUnavailable as exc:
                logger.warning("Text to speech failed: %s", exc)
                if not turn.cancelled:
                    await self.error("text_to_speech_failed", UNAVAILABLE)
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
        await self.finish(turn, "completed", output)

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
            await self.finish(turn, "failed")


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
