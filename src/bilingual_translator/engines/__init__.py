"""Translation engine registry and factory."""

from typing import Any

from bilingual_translator.engines.base import TranslationEngine

_REGISTRY: dict[str, type[TranslationEngine]] = {}


def register_engine(name: str):
    """Decorator to register a TranslationEngine subclass under a given name."""

    def decorator(cls: type[TranslationEngine]):
        _REGISTRY[name.lower()] = cls
        cls.name = name.lower()
        return cls

    return decorator


def get_engine(name: str, args: Any) -> TranslationEngine:
    """Instantiate a registered translation engine given engine name and CLI args."""
    # Ensure standard engines are imported and registered
    from bilingual_translator.engines import google_v2, openai_llm  # noqa: F401

    key = name.lower()
    if key not in _REGISTRY:
        available = ", ".join(sorted(_REGISTRY.keys()))
        raise ValueError(f"Unknown translation engine: '{name}'. Available engines: {available}")

    engine_cls = _REGISTRY[key]
    return engine_cls.from_args(args)  # type: ignore[attr-defined]


__all__ = ["TranslationEngine", "register_engine", "get_engine"]
