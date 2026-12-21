"""The Kokoro voices the app offers, as plain data.

The backend's only copy of this list. :mod:`app.backend.services.model_registry`
publishes it to the app over ``/models/tts`` instead of holding its own, so a voice
cannot be added on one side only.

Deliberately dependency-free. The list used to live in :mod:`app.backend.pipeline.kokoro_tts`,
which imports numpy and soundfile; a module that every route imports could not afford to
read it from there and kept a copy instead. Nothing here imports anything, so a caller as
cheap as a request handler can use it directly.

The app's three voice pickers still hold their own lists, because a dropdown has to fill
when the daemon is not running. They cannot import this file across the language boundary,
so ``test_data_integrity`` pins their ids to it: a voice added here and nowhere else, or
there and not here, fails the suite rather than reaching a user as a voice that stories
refuse. Only the ids are pinned, not the labels -- each picker words them to fit its own
layout, and that is presentation rather than fact.
"""
from __future__ import annotations

from typing import NamedTuple


class Voice(NamedTuple):
    """One Kokoro voice. ``id`` is Kokoro's own; the rest is how people refer to it."""

    id: str
    name: str
    accent: str
    gender: str


# Kokoro's eight English voices, in the order the registry publishes them.
VOICES: tuple[Voice, ...] = (
    Voice("af_heart", "Heart", "American", "Female"),
    Voice("af_bella", "Bella", "American", "Female"),
    Voice("af_sarah", "Sarah", "American", "Female"),
    Voice("af_nicole", "Nicole", "American", "Female"),
    Voice("am_adam", "Adam", "American", "Male"),
    Voice("am_michael", "Michael", "American", "Male"),
    Voice("bf_emma", "Emma", "British", "Female"),
    Voice("bm_george", "George", "British", "Male"),
)

VOICE_IDS: tuple[str, ...] = tuple(v.id for v in VOICES)


def registry_label(voice: Voice) -> str:
    """The name ``/models/tts`` has always reported, e.g. ``American Female - Heart``."""
    return f"{voice.accent} {voice.gender} - {voice.name}"
