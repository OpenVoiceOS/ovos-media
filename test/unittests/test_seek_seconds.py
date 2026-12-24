"""The voice skill reads a seek amount as a length of time."""
from types import SimpleNamespace

import pytest

from ovos_media.skill import OCPVoiceSkill

CASES = [
    ("en-US", "skip forward 30 seconds", 30),
    ("en-US", "skip ahead two minutes", 120),
    ("en-US", "skip forward 1.5 minutes", 90),
    ("en-US", "skip forward", 10),
    ("pt-PT", "avança trinta segundos", 30),
    ("de-DE", "spring zwei minuten vor", 120),
    ("de-DE", "spring 45 sekunden vor", 45),
    # an ordinal is no amount
    ("en-US", "skip the first 30 seconds", 30),
    ("da-DK", "spol tredive sekunder frem", 30),
    # the samples of da-dk/seek_forward.intent and seek_backward.intent
    ("da-DK", "spol 30 sekunder frem", 30),
    ("da-DK", "spol et minut frem", 60),
    ("da-DK", "hop to minutter frem", 120),
    ("da-DK", "spol frem et minut", 60),
    ("da-DK", "spol frem", 10),
    ("da-DK", "spol lidt frem", 10),
    ("da-DK", "hop to minutter tilbage", 120),
    ("da-DK", "spol tilbage et minut", 60),
    ("da-DK", "spol halvandet minut frem", 90),
    ("da-DK", "spol to minutter og tredive sekunder frem", 150),
    ("en-US", "skip back a minute and a half", 90),
    ("en-US", "skip ahead a couple of minutes", 120),
    ("en-US", "skip 2 minutes and 30 seconds", 150),
    ("en-US", "skip forward an hour", 3600),
    ("en-US", "skip forward half a second", 10),
    ("en-US", "skip forward 30", 30),
    ("pt-PT", "avança dois minutos", 120),
    ("pt-PT", "avança um minuto e meio", 90),
    ("es-ES", "avanza un minuto", 60),
    ("nl-NL", "anderhalve minuut vooruit", 90),
]


# chronologia reads no length or a wrong one: the issue, then the request
WRONG_LENGTHS = [
    ("chronologia#2024", "en-US", "skip ahead a second please", 1),
    ("chronologia#2025", "en-US", "skip forward 1 1/2 minutes", 90),
    ("chronologia#2025", "en-US", "skip forward 1½ minutes", 90),
    ("chronologia#2025", "da-DK", "spol et par minutter frem", 120),
]
CASES += [pytest.param(*row, marks=pytest.mark.xfail(strict=True, reason=issue))
          for issue, *row in WRONG_LENGTHS]


@pytest.mark.parametrize("lang,utterance,seconds", CASES)
def test_extract_seconds(lang, utterance, seconds):
    skill = SimpleNamespace(lang=lang)
    message = SimpleNamespace(data={"utterance": utterance})
    result = OCPVoiceSkill._extract_seconds(skill, message)
    assert result == seconds
    assert type(result) is type(seconds)
