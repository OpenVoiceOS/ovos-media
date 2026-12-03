# AGENTS.md
<!-- agent-hint
covers: purpose, repo map, setup and test commands, and enforced rules for ovos-media
source: pyproject.toml, .github/workflows/, ovos_media/
generated: no
verify: test -d ovos_media/player && test -d test/unittests && test -d test/end2end && grep -q 'ovos-media = "ovos_media.__main__:main"' pyproject.toml
see: docs/index.md
-->

`ovos-media` is the OVOS media player daemon. It plays audio, video and web media, keeps the queue and the playback state, and publishes that state on the MessageBus and over MPRIS. Documentation starts at [docs/index.md](docs/index.md).

## Map

| Path | Content |
| :--- | :--- |
| `ovos_media/service.py`, `__main__.py` | `MediaService` thread and the `ovos-media` command |
| `ovos_media/player/` | `OCPMediaPlayer`, backend events, queue policy, dispatcher, queue and tree, now playing, roster and adapters |
| `ovos_media/player/handlers.py` | `BusHandlersMixin`, the player methods that answer bus requests and queries |
| `ovos_media/media_backends/` | Audio, video and web backend managers (`BaseMediaService`) |
| `ovos_media/bus/` | Bus registration table and payload schemas |
| `ovos_media/catalog/` | Announced skills, liked songs, play history, keywords |
| `ovos_media/mpris/` | D-Bus exporter and external-player manager |
| `ovos_media/skill.py`, `locale/` | The voice skill and its intents and dialogs |
| `docs/` | The documentation, one page per task |
| `test/unittests/`, `test/end2end/` | Tests |

## Setup and tests

```bash
uv venv && uv pip install --prerelease=allow -e ".[test]"
uv run --no-sync pytest test/unittests
uv run --no-sync pytest test/end2end
```

CI runs the full suite. Run the tests that your change touches.

## Rules

- Branch from `dev` and open the pull request against `dev`. Never push to `dev` or `master`.
- Use conventional commits. Use `feat:` only for user-visible features. Never edit `ovos_media/version.py` or `CHANGELOG.md`.
- Use `uv`, floor pins and `--prerelease=allow`. Add no dependency without the maintainer's approval.
- A change to a bus topic, a config key or a default updates `docs/` in the same pull request.
- Keep docs in Simplified Technical English with no dates and no history. Each page starts with an agent hint and ends with a navigation footer.
- Playback state changes only on the dispatcher thread. Do not call player methods from other threads. See [Architecture](docs/architecture.md#execution-model).

---
[Home](docs/index.md)
