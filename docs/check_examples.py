"""Compare the tables and examples of the docs with the source.

Reads the source as text and AST. It does not import ovos_media.
Run it from any folder: ``python3 docs/check_examples.py``.
Exit status 1 on a difference.
"""
import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
SOURCE = ROOT / "ovos_media"
LEADERS = ["pt-PT", "pt-BR", "es-CO", "fr-FR", "it-IT", "de-DE", "nl-NL",
           "da-DK", "kab", "hi-IN", "bn-IN", "mwr"]

errors = []


def check(ok, message):
    if not ok:
        errors.append(message)


def page(name):
    return (DOCS / name).read_text(encoding="utf-8")


def section(text, heading):
    """The text below *heading*, up to the next heading of the same or a
    higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    body = text.split(heading + "\n", 1)[1]
    return re.split(rf"^#{{1,{level}}} ", body, flags=re.M)[0]


def rows(text):
    """The body rows of each Markdown table in *text*."""
    out, in_body = [], False
    for line in text.splitlines():
        if not line.startswith("|"):
            in_body = False
        elif set(line) <= set("|:- "):
            in_body = True
        elif in_body:
            out.append([c.strip() for c in re.split(r"(?<!\\)\|", line)[1:-1]])
    return out


def ticked(cell):
    return re.findall(r"`([^`]+)`", cell)


def check_bus_topics():
    topics, gated = set(), set()
    tree = ast.parse((SOURCE / "bus" / "api.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "BusHandler":
            topic = node.args[0].value
            topics.add(topic)
            if any(k.arg == "gated" and k.value.value for k in node.keywords):
                gated.add(topic)

    answered = section(page("bus-api.md"), "## Topics the daemon answers")
    listed = {t for row in rows(answered) for t in ticked(row[0])}
    check(listed == topics,
          f"bus-api.md topics differ from bus/api.py: only in docs "
          f"{sorted(listed - topics)}, only in source {sorted(topics - listed)}")
    listed_gated = set()
    for heading in ("### Transport and queue (gated, run on the dispatcher)",
                    "### Legacy topics (gated, run on the dispatcher)"):
        for row in rows(section(answered, heading)):
            listed_gated.update(ticked(row[0]))
    check(listed_gated == gated,
          f"bus-api.md gated topics differ: only in docs "
          f"{sorted(listed_gated - gated)}, only in source "
          f"{sorted(gated - listed_gated)}")

    session_gated = set()
    for row in rows(section(page("sessions.md"), "## Implementation")):
        if row[0] == "Player":
            for name in ticked(row[1]):
                if name.startswith("."):
                    name = "ovos.common_play" + name
                if name.endswith(".*"):
                    session_gated.update(t for t in gated if t.startswith(name[:-1]))
                else:
                    session_gated.add(name)
    check(session_gated == gated,
          f"sessions.md gated topics differ: only in docs "
          f"{sorted(session_gated - gated)}, only in source "
          f"{sorted(gated - session_gated)}")
    print(f"bus topics: {len(topics)} registered, {len(gated)} gated")


def config_reads():
    """Each config key that the source reads, with the defaults it gives."""
    reads = {}
    for path in SOURCE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        fallbacks = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
                fallbacks[id(node.values[0])] = node.values[1]
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            method = node.func.attr
            receiver = ast.unparse(node.func.value)
            if method == "_cfg":
                pass
            elif method != "get" or receiver not in (
                    "self.config", "self.ocp_config", "history_cfg", "plug_cfg"):
                continue
            if not (node.args and isinstance(node.args[0], ast.Constant)):
                continue
            default = node.args[1] if len(node.args) > 1 else fallbacks.get(id(node))
            try:
                value = None if default is None else ast.literal_eval(default)
            except ValueError:
                continue
            reads.setdefault(node.args[0].value, []).append(value)
    return reads


def doc_default(cell):
    text = " ".join(ticked(cell)) or cell
    if text.startswith("none") or text == "unset":
        return None
    return json.loads(text)


def check_config():
    reads = config_reads()
    documented, compared = set(), 0
    tables = [("configuration.md", "## Declaring backends", 2),
              ("configuration.md", "## Playback behaviour", 2),
              ("configuration.md", "## Play history", 2),
              ("configuration.md", "## MPRIS", 2),
              ("mpris.md", "## Configuration", 2)]
    for name, heading, column in tables:
        for row in rows(section(page(name), heading)):
            key = ticked(row[0])
            if not key:
                continue
            key = key[0].split(".")[-1]
            documented.add(key)
            # the two entry-key rows: the second column is the default
            index = 1 if len(row) == 3 else column
            if key in ("module", "aliases") or key.endswith("_players"):
                continue
            expected = doc_default(row[index])
            check(key in reads and expected in reads[key],
                  f"{name}: default of {key!r} is {row[index]!r}, the source "
                  f"gives {reads.get(key)}")
            compared += 1
    for row in rows(section(page("configuration.md"), "## Backend selection")):
        documented.update(ticked(row[0]))
    missing = set(reads) - documented - {"history"}
    check(not missing, f"configuration.md misses the keys {sorted(missing)}")
    print(f"config: {len(reads)} keys read, {compared} defaults compared")


def check_status_keys():
    tree = ast.parse((SOURCE / "player" / "dispatcher.py").read_text(encoding="utf-8"))
    func = next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == "as_status_dict")
    ret = next(n for n in ast.walk(func) if isinstance(n, ast.Return))
    keys = [k.value for k in ret.value.keys]
    block = re.search(r"```text\n(.*?)```", page("getting-started.md"), re.S).group(1)
    check(ast.literal_eval(block.strip()) == sorted(keys),
          "getting-started.md status keys differ from as_status_dict")
    row = next(r for r in rows(page("bus-api.md"))
               if r[0] == "`ovos.common_play.status`")
    check(ticked(row[1])[1:] == keys,
          "bus-api.md status keys differ from as_status_dict")
    print(f"status reply: {len(keys)} keys")


def resource_lines(path):
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")]


def check_voice():
    text = page("voice-commands.md")
    registered = set(re.findall(r'register_intent_file\("([a-z_]+\.intent)"',
                                (SOURCE / "skill.py").read_text(encoding="utf-8")))
    english, danish = SOURCE / "locale" / "en-us", SOURCE / "locale" / "da-dk"
    answers = {resource_lines(p)[0] for p in english.glob("*.dialog")}
    listed = set()
    for row in rows(section(text, "## Intents")):
        intent = ticked(row[0])[0]
        listed.add(intent)
        if intent not in registered:
            continue
        check(row[1] in resource_lines(english / intent),
              f"{intent}: en-US sentence {row[1]!r} is not in the file")
        check(row[2] in resource_lines(danish / intent),
              f"{intent}: da-DK sentence {row[2]!r} is not in the file")
        check(not row[3] or row[3] in answers,
              f"{intent}: {row[3]!r} is not the first line of a dialog")
    check(listed == registered,
          f"voice-commands.md intents differ: only in docs "
          f"{sorted(listed - registered)}, only in skill.py "
          f"{sorted(registered - listed)}")

    locales = {p.name.lower() for p in (SOURCE / "locale").iterdir() if p.is_dir()}
    table = rows(section(text, "## Languages"))
    check([r[0] for r in table[:len(LEADERS)]] == LEADERS,
          "voice-commands.md: the leader languages are not first and in order")
    supported = {r[0].lower() for r in table if r[1] == "supported"}
    check(supported == locales,
          f"voice-commands.md supports {sorted(supported)}, locale/ has {sorted(locales)}")
    print(f"voice: {len(registered)} intents, {len(locales)} languages")


def check_pages():
    pages = {p.name for p in DOCS.glob("*.md")} - {"index.md"}
    linked = set(re.findall(r"\]\(([a-z0-9-]+\.md)\)", page("index.md")))
    check(linked == pages, f"index.md links differ: {sorted(linked ^ pages)}")
    blocks = paths = 0
    for path in [ROOT / "README.md", ROOT / "AGENTS.md", *DOCS.glob("*.md")]:
        text = path.read_text(encoding="utf-8")
        for block in re.findall(r"```json\n(.*?)```", text, re.S):
            blocks += 1
            try:
                json.loads(block)
            except json.JSONDecodeError as error:
                check(False, f"{path.name}: bad JSON block: {error}")
        for name in re.findall(r"`(ovos_media/[\w./]+)`", text):
            paths += 1
            check((ROOT / name).exists(), f"{path.name}: {name} does not exist")
    print(f"pages: {len(pages)} linked, {blocks} JSON blocks, {paths} source paths")


check_bus_topics()
check_config()
check_status_keys()
check_voice()
check_pages()
for error in errors:
    print("DIFF:", error)
print(f"{len(errors)} differences")
sys.exit(1 if errors else 0)
