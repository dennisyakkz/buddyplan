"""Voice settings in the web admin (REQ-BE-121)."""

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.models import VoiceConfig
from app.services import ai_buddy
from app.services.voice import phrases

# Speech services per direction (REQ-BE-122); the keys are the values stored in VoiceConfig.
STT_PROVIDERS = {"azure": "Azure AI Speech"}
TTS_PROVIDERS = {"azure": "Azure AI Speech"}

DEFAULT_LANGUAGE = "nl-NL"
DEFAULT_VOICE = "nl-NL-FennaNeural"
UNAVAILABLE_MESSAGE = "De spraakassistent is niet beschikbaar."


def get_config(db: Session) -> VoiceConfig | None:
    return db.query(VoiceConfig).order_by(VoiceConfig.id).first()


def _complete(cfg: VoiceConfig | None) -> bool:
    return bool(
        cfg
        and cfg.stt_provider in STT_PROVIDERS
        and cfg.stt_key
        and cfg.stt_region
        and cfg.tts_provider in TTS_PROVIDERS
        and cfg.tts_key
        and cfg.tts_region
    )


def is_available(db: Session) -> bool:
    """On, with both speech services set, and the AI buddy available (REQ-BE-121)."""
    cfg = get_config(db)
    return bool(cfg and cfg.enabled and _complete(cfg) and ai_buddy.is_configured(db))


def config_to_dict(db: Session) -> dict:
    cfg = get_config(db)
    return {
        "enabled": bool(cfg and cfg.enabled),
        "stt_provider": (cfg.stt_provider if cfg else None) or "azure",
        "stt_providers": [{"id": k, "name": v} for k, v in STT_PROVIDERS.items()],
        "has_stt_key": bool(cfg and cfg.stt_key),
        "stt_key_hint": ai_buddy.api_key_hint(cfg.stt_key if cfg else None),
        "stt_region": (cfg.stt_region if cfg else None) or "",
        "tts_provider": (cfg.tts_provider if cfg else None) or "azure",
        "tts_providers": [{"id": k, "name": v} for k, v in TTS_PROVIDERS.items()],
        "has_tts_key": bool(cfg and cfg.tts_key),
        "tts_key_hint": ai_buddy.api_key_hint(cfg.tts_key if cfg else None),
        "tts_region": (cfg.tts_region if cfg else None) or "",
        "language": (cfg.language if cfg else None) or DEFAULT_LANGUAGE,
        "voice": (cfg.voice if cfg else None) or DEFAULT_VOICE,
        "extra_words": (cfg.extra_words if cfg else None) or "",  # REQ-BE-152
        "complete": _complete(cfg),
        "available": is_available(db),
        "ai_available": ai_buddy.is_configured(db),
    }


def _key(value: str | None, clear: bool, current: str | None) -> str | None:
    """An empty or missing key keeps the stored one: the page never receives it back."""
    if clear:
        return None
    if value and value.strip():
        return value.strip()[:255]
    return current


def update_config(
    db: Session,
    *,
    enabled: bool | None = None,
    stt_provider: str | None = None,
    stt_key: str | None = None,
    clear_stt_key: bool = False,
    stt_region: str | None = None,
    tts_provider: str | None = None,
    tts_key: str | None = None,
    clear_tts_key: bool = False,
    tts_region: str | None = None,
    language: str | None = None,
    voice: str | None = None,
    extra_words: str | None = None,
) -> VoiceConfig:
    if extra_words is not None:
        extra_words = phrases.check_extra_words(extra_words)
    if stt_provider is not None and stt_provider not in STT_PROVIDERS:
        raise ValueError("Onbekende dienst voor spraakherkenning")
    if tts_provider is not None and tts_provider not in TTS_PROVIDERS:
        raise ValueError("Onbekende dienst voor spraakuitvoer")
    cfg = get_config(db)
    if not cfg:
        cfg = VoiceConfig(enabled=False)
        db.add(cfg)
    if enabled is not None:
        cfg.enabled = enabled
    if stt_provider is not None:
        cfg.stt_provider = stt_provider
    if tts_provider is not None:
        cfg.tts_provider = tts_provider
    cfg.stt_key = _key(stt_key, clear_stt_key, cfg.stt_key)
    cfg.tts_key = _key(tts_key, clear_tts_key, cfg.tts_key)
    if stt_region is not None:
        cfg.stt_region = stt_region.strip().lower()[:50] or None
    if tts_region is not None:
        cfg.tts_region = tts_region.strip().lower()[:50] or None
    if language is not None:
        cfg.language = language.strip()[:20] or DEFAULT_LANGUAGE
    if voice is not None:
        cfg.voice = voice.strip()[:100] or DEFAULT_VOICE
    if extra_words is not None:
        cfg.extra_words = extra_words or None
        phrases.clear_cache()
    cfg.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(cfg)
    return cfg
