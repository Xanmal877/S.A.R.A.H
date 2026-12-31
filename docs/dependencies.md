# Dependencies (#124)

## Lock files

The `requirements*.txt` files stay the short lists of what is wanted. `python3 scripts/lock_requirements.py` (needs the network and pip) writes a `.lock` beside each: every package, exact version, sha256, for Linux x86-64 and CPython 3.12 to 3.14. `service install` and `service update` then install from the locks with `--require-hashes --only-binary :all:`, and `sarah_ctl.py doctor` compares `.venv` with them.

**No lock is committed yet.** Until one is, installs are unhashed and say so.

## Review, December 30, 2026 (provisional)

Limits of this review: PyPI and the OSV API could not be reached. Versions, dates, licences and advisories below come from web search results, not from an OSV query. Entries marked `*` are from general knowledge and were not checked. Only the listed packages are covered; what they pull in is unknown until the locks exist. Redo it from the locks.

"Latest seen" is what a new lock would likely pick for an unpinned package. A wheel runs no code at install, and the locks install wheels only.

| Package | Version | Needed for, by | Licence | Last release seen | Native code* | Advisories seen | Downloads at run time |
|---|---|---|---|---|---|---|---|
| Pillow | 13.0.0 (pinned) | base: screen capture | MIT-CMU* | 2026-10-16 | yes | earlier versions only (CVE-2026-112900, CVE-2026-112398) | none* |
| psutil | 7.2.2 (pinned) | base: system readings | BSD-3-Clause* | not checked | yes | none seen | none* |
| requests | 2.34.2 (pinned) | base: model and web requests | Apache-2.0* | not checked | no | none seen | none* |
| zeroconf | 0.154.1 (pinned) | base: finding peers (mDNS) | **LGPL-2.1-or-later\*** | 2026-12-08 | yes | fixed here: GHSA-5pcw-896j-q867, GHSA-r726-9f4m-6285 | none* |
| mcp | 1.30.0 (pinned) | soul MCP server | MIT* | not checked | no | fixed here: GHSA-qx49-fqc8-xw99, GHSA-84m7-p3x7-pcfv, GHSA-rwrf-2pqf-9j8j, GHSA-5h93-6whr-6q8j, GHSA-w4fh-qvv9-3v23 | none* |
| discord.py | 2.7.1 latest seen | Discord bot | MIT | 2026-03-03 | no | none seen | none* |
| PyNaCl | latest | Discord voice (by discord.py) | Apache-2.0* | not checked | yes | CVE-2025-69277 below 1.6.2 | none* |
| davey | latest | Discord voice encryption (by discord.py) | MIT | not checked | yes | none seen | none* |
| python-dotenv | latest | Discord `.env` | BSD-3-Clause* | not checked | no | **GHSA-3f4c-pq79-c39p** up to 1.2.4 (fixed 1.2.5); CVE-2026-28684 below 1.2.2 | none* |
| ollama | 0.6.5 latest seen | Discord chat | MIT | 2026-12-03 | no | none seen | none by the client* |
| yt-dlp | latest | Discord music | Unlicense* | not checked | no | several below 2026.7.4 (GHSA-6v4j-43gg-vj32, GHSA-vx4q-3cr2-7cg2, GHSA-g3gw-q23r-pgqm and others) | fetches the pages and streams asked for; may fetch extractor helper code* |
| pytz | 2026.6 latest seen | Discord quiz times | MIT | 2026-10-29 | no | none seen | none* |
| requests (Discord list) | with base | Discord | as above | | | | |
| playwright | 1.66.1 latest seen | browser control | Apache-2.0 | 2026-12-18 | yes (bundles Node.js) | none seen | **browser builds** (`playwright install firefox`, run by hand) |
| playwright-stealth | 2.0.3 latest seen | browser control | MIT | 2026-04-04, one maintainer | no | none seen | none* |
| numpy | 2.6.0 latest seen | voice: audio arrays | BSD-3-Clause and others | 2026-12-28 | yes | not checked | none* |
| sounddevice | 0.5.6 latest seen | voice: microphone | MIT | 2026-08-17 | uses system PortAudio | not checked | none* |
| faster-whisper | 1.2.1 latest seen | voice: speech to text | MIT | 2025-10-31 (over a year) | via CTranslate2 | not checked | **the Whisper model** (`base`) from Hugging Face on first use* |
| openwakeword | see below | voice: wake word | code Apache-2.0, **bundled models CC BY-NC-SA 4.0 (non-commercial)** | 0.6.0; date not seen | via ONNX Runtime | not checked | 0.6.0 downloads models; 0.4.0 carries them* |
| piper-tts | 1.9.3 latest seen | voice: speech | **GPL-3.0-or-later** | 2026-12-28 | yes (embeds espeak-ng) | not checked | none by itself; voices are fetched by hand, each with its own licence |

## To act on

1. **openwakeword and Python 3.12 or newer.** 0.6.0 requires `tflite-runtime` on Linux, which has no wheel for these Pythons. With wheels only, pip would fall back to an older release without saying so. `modules/audio/wake_word.py` passes `wakeword_model_paths` and looks for bundled models, which fits 0.4.0*. Recommendation: pin `openwakeword==0.4.0` in the voice list once the lock run confirms what resolves. 0.4.0 is from April 2023 and old.
2. **piper-tts 1.9** renamed its module to `piper_tts`. `import piper` still works with a deprecation warning and is to be removed in 2.0. Recommendation: move `modules/audio/tts.py` to the new name, or hold `piper-tts<2`.
3. **Licences:** piper-tts (GPL) and the openWakeWord models (non-commercial) limit redistribution and commercial use. Fine for private use*; decide before shipping either.
4. **Advisories and use here:** the bot calls only `load_dotenv`, and calls yt-dlp as a library with `download=False`; the advisories seen concern `dotenv list`, `set_key`, `--exec`, `--write-link`, aria2c and `--netrc-cmd`. No list was changed. After locking, check that python-dotenv is at least 1.2.5 and yt-dlp at least 2026.7.4.
5. **pyserial** is imported for robot hardware and is on no list: it is installed by hand (`modules/robotics/transport.py` says so).
