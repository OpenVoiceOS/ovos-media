"""The voice skill reads a seek amount as a length of time."""
from types import SimpleNamespace

import pytest
from ovos_workshop.resource_files import SkillResources

from ovos_media.skill import RESOURCES_DIR, OCPVoiceSkill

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
    # no seek in days or weeks
    ("en-US", "skip forward in 7 days", 10),
    ("en-US", "skip ahead in two weeks notice", 10),
    ("da-DK", "spol syv dage frem", 10),
    ("de-DE", "spring sieben tage vor", 10),
    ("en-US", "skip forward 3 hours", 10800),
    # only a length after the seek word counts
    ("en-US", "one second, skip back two minutes", 120),
    ("en-US", "wait a second skip forward", 10),
    ("en-US", "give me 5 minutes, fast forward 20 seconds", 20),
    ("da-DK", "et sekund, hop to minutter tilbage", 120),
    ("da-DK", "vent et sekund spol frem", 10),
    ("en-US", "30 seconds back", 30),
    ("en-US", "forward 15 seconds", 15),
    ("en-US", "skip the next minute", 60),
    ("en-US", "rewind the last minute", 60),
    ("en-US", "skip the next hour", 3600),
    ("en-US", "rewind the last two minutes", 120),
    ("en-US", "skip the last 30 seconds", 30),
    ("en-US", "skip the next song", 10),
    ("da-DK", "spol det næste minut frem", 60),
    ("da-DK", "spol det sidste minut tilbage", 60),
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
    resources = SkillResources(RESOURCES_DIR, lang)
    skill = SimpleNamespace(lang=lang, voc_list=lambda name: [
        word for words in resources.load_vocabulary_file(name) for word in words])
    message = SimpleNamespace(data={"utterance": utterance})
    result = OCPVoiceSkill._extract_seconds(skill, message)
    assert result == seconds
    assert type(result) is type(seconds)
