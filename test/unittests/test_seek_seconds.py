"""The voice skill reads a seek amount with numtag."""
from types import SimpleNamespace

import pytest

from ovos_media.skill import OCPVoiceSkill

# values from ovos-number-parser 24.7.0a1 extract_number, then the skill's own
# "minute" scaling
CASES = [
    ("en-US", "skip forward 30 seconds", 30),
    ("en-US", "skip ahead two minutes", 120),
    ("en-US", "skip forward 1.5 minutes", 90.0),
    ("en-US", "skip forward", 10),
    ("pt-PT", "avança trinta segundos", 30),
    ("de-DE", "spring zwei minuten vor", 120),
    ("de-DE", "spring 45 sekunden vor", 45),
    # an ordinal is no amount
    ("en-US", "skip the first 30 seconds", 30),
    ("da-DK", "spol tredive sekunder frem", 30),
]


@pytest.mark.parametrize("lang,utterance,seconds", CASES)
def test_extract_seconds(lang, utterance, seconds):
    skill = SimpleNamespace(lang=lang)
    message = SimpleNamespace(data={"utterance": utterance})
    result = OCPVoiceSkill._extract_seconds(skill, message)
    assert result == seconds
    assert type(result) is type(seconds)
