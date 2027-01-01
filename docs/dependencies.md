# Dependencies (#124)

## Isolated desktop experiments (#173–175)

Neither test host is a Sarah service dependency. The [virtual KWin test harness](../prototypes/kde/README.md) uses the distribution's `/usr/bin/python3` with PyGObject (`gi`), Pycairo (`cairo`), GI Cairo support, GTK 3 and GtkLayerShell typelibs, Plasma 6 KWin, D-Bus, `gdbus` and GNU `timeout`. `protocol` is a sibling Python module, not a PyPI package. Keep these system bindings out of the service venv and off the travel profile. The [VRM experiment](../prototypes/vrm/README.md) has its own npm lock for Three, Pixiv and build tools; the synthetic body check needs Node. No renderer or compositor dependency is started by the daemon.

## Lock files

The `requirements*.txt` files stay the short lists of what is wanted. Beside each is a `.lock`: every package, direct or not, as an exact version with sha256 hashes, for Linux x86-64 and CPython 3.12 to 3.14. `service install` and `service update` install from the locks with `--require-hashes --only-binary :all:`, and `sarah_ctl.py doctor` compares `.venv` with them.

`python3 scripts/lock_requirements.py` makes them again (network and pip 26 needed) and prints what changed. It takes no release younger than three days: a hijacked release is usually found within days. Run the tests and repeat the review below after it.

Checked on December 30, 2026 with CPython 3.13: the base and voice locks install cleanly in an empty environment, the main modules import, the wake-word model runs, and Piper and Whisper load. The browser, Discord and soul MCP locks were resolved and hashed, not installed.

## Review, December 30, 2026

81 packages. Versions, licences and dates come from the PyPI API, advisories from the OSV API. "Native" means the wheel holds compiled code. A wheel runs no code at install.

| Package | Version | For | Licence | Released | Native | Advisories |
|---|---|---|---|---|---|---|
| aiohappyeyeballs | 2.7.1 | Discord | Python Software Foundation License | 2026-07-01 | no | none |
| aiohttp | 3.14.5 | Discord | Apache-2.0 AND MIT | 2026-10-11 | yes | none |
| aiosignal | 1.4.0 | Discord | Apache Software License | 2025-07-03 | no | none |
| annotated-types | 0.9.0 | Discord, soul MCP | MIT | 2026-12-28 | no | none |
| anyio | 4.16.0 | voice, Discord, soul MCP | MIT | 2026-11-01 | no | none |
| attrs | 26.1.0 | Discord, soul MCP | MIT | 2026-03-19 | no | none |
| audioop-lts | 0.3.1 | Discord | PSF-2.0 | 2026-12-15 | yes | none |
| av | 19.1.0 | voice | BSD-3-Clause | 2026-12-12 | yes | none |
| certifi | 2026.11.20 | base, Discord, soul MCP | Mozilla Public License 2.0 (MPL 2.0) | 2026-11-20 | no | none |
| cffi | 2.1.1 | voice, Discord, soul MCP | MIT-0 | 2026-08-03 | yes | none |
| charset-normalizer | 3.5.3 | base, Discord | MIT | 2026-11-23 | yes | none |
| click | 8.5.1 | voice, soul MCP | BSD-3-Clause | 2026-11-06 | no | none |
| cloudpickle | 3.1.3 | voice | BSD-3-Clause | 2026-11-18 | no | none |
| cryptography | 51.0.1 | soul MCP | Apache-2.0 OR BSD-3-Clause | 2026-12-04 | yes | none |
| ctranslate2 | 4.9.5 | voice | MIT | 2026-12-24 | yes | none |
| davey | 0.2.1 | Discord | MIT License | 2026-12-12 | yes | none |
| discord-py | 2.7.1 | Discord | MIT License | 2026-03-03 | no | none |
| faster-whisper | 1.2.1 | voice | MIT License | 2025-10-31 | no | none |
| filelock | 4.7.0 | voice | MIT | 2026-12-18 | no | none |
| flatbuffers | 26.12.11 | voice | Apache 2.0 | 2026-12-12 | no | none |
| frozenlist | 1.8.0 | Discord | Apache-2.0 | 2025-10-06 | yes | none |
| fsspec | 2026.9.0 | voice | BSD-3-Clause | 2026-09-18 | no | none |
| greenlet | 3.5.6 | browser | MIT AND PSF-2.0 | 2026-09-14 | yes | none |
| h11 | 0.16.0 | voice, Discord, soul MCP | MIT License | 2025-04-24 | no | none |
| hf-xet | 1.8.2 | voice | Apache-2.0 | 2026-12-08 | yes | none |
| httpcore | 1.0.9 | Discord, soul MCP | BSD-3-Clause | 2025-04-24 | no | none |
| httpcore2 | 2.18.2 | voice | BSD-3-Clause | 2026-12-23 | no | none |
| httpx | 0.29.0 | Discord, soul MCP | BSD-3-Clause | 2026-11-26 | no | none |
| httpx-sse | 0.4.3 | soul MCP | MIT | 2025-10-10 | no | none |
| httpx2 | 2.18.2 | voice | BSD-3-Clause | 2026-12-23 | no | none |
| huggingface-hub | 2.8.0 | voice | Apache Software License | 2026-12-17 | no | none |
| idna | 3.22 | base, voice, Discord, soul MCP | BSD-3-Clause | 2026-12-10 | no | none |
| ifaddr | 0.2.0 | base | MIT License | 2022-06-15 | no | none |
| joblib | 1.6.0 | voice | BSD-3-Clause | 2026-08-31 | no | none |
| jsonschema | 4.26.0 | soul MCP | MIT | 2026-01-07 | no | none |
| jsonschema-specifications | 2025.9.1 | soul MCP | MIT | 2025-09-08 | no | none |
| mcp | 1.30.0 | soul MCP | MIT License | 2026-09-07 | no | none |
| multidict | 7.3.0 | Discord | Apache-2.0 | 2026-12-15 | yes | none |
| narwhals | 2.31.0 | voice | MIT | 2026-12-08 | no | none |
| numpy | 2.5.5 | voice | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | 2026-11-15 | yes | none |
| ollama | 0.6.5 | Discord | MIT | 2026-12-03 | no | none |
| onnxruntime | 1.32.0 | voice | MIT License | 2026-11-13 | yes | none |
| openwakeword | 0.4.0 | voice | Apache Software License | 2023-04-22 | no | none |
| packaging | 26.4 | voice | Apache-2.0 OR BSD-2-Clause | 2026-11-23 | no | none |
| pathvalidate | 3.3.1 | voice | MIT License | 2025-06-15 | no | none |
| pillow | 13.0.0 | base | MIT-CMU | 2026-10-16 | yes | GHSA-rr9w-vmjp-9cg9 |
| piper-tts | 1.9.2 | voice | GPL-3.0-or-later | 2026-12-15 | yes | none |
| playwright | 1.66.1 | browser | Apache-2.0 | 2026-12-18 | yes | none |
| playwright-stealth | 2.0.3 | browser | MIT | 2026-04-04 | no | none |
| propcache | 0.5.4 | Discord | Apache-2.0 | 2026-09-16 | yes | none |
| protobuf | 7.37.1 | voice | BSD-3-Clause | 2026-12-18 | yes | none |
| psutil | 7.2.2 | base | BSD-3-Clause | 2026-01-28 | yes | none |
| pycparser | 3.12 | voice, Discord, soul MCP | BSD-3-Clause | 2026-10-22 | no | none |
| pydantic | 2.14.4 | Discord, soul MCP | MIT | 2026-11-19 | no | none |
| pydantic-core | 2.50.5 | Discord, soul MCP | MIT | 2026-11-19 | yes | none |
| pydantic-settings | 2.16.4 | soul MCP | MIT | 2026-12-03 | no | none |
| pyjwt | 2.15.1 | soul MCP | MIT | 2026-09-28 | no | none |
| pynacl | 1.6.2 | Discord | Apache Software License | 2026-01-01 | yes | none |
| python-dotenv | 1.2.5 | Discord, soul MCP | BSD-3-Clause | 2026-12-26 | no | none |
| python-multipart | 0.0.37 | soul MCP | Apache-2.0 | 2026-12-18 | no | none |
| pytz | 2026.6 | Discord | MIT License | 2026-10-29 | no | none |
| pyyaml | 6.0.5 | voice | MIT License | 2026-12-15 | yes | none |
| referencing | 0.37.0 | soul MCP | MIT | 2025-10-13 | no | none |
| requests | 2.34.2 | base, Discord | Apache Software License | 2026-05-14 | no | none |
| rpds-py | 2026.12.2 | soul MCP | MIT | 2026-12-24 | yes | none |
| scikit-learn | 1.10.0 | voice | BSD-3-Clause | 2026-12-09 | yes | none |
| scipy | 1.18.1 | voice | BSD License | 2026-08-21 | yes | none |
| sounddevice | 0.5.6 | voice | MIT | 2026-08-17 | yes | none |
| sse-starlette | 5.0.0 | soul MCP | BSD-3-Clause | 2026-12-27 | no | none |
| starlette | 1.11.2 | soul MCP | BSD-3-Clause | 2026-12-19 | no | none |
| threadpoolctl | 3.8.0 | voice | BSD-3-Clause | 2026-11-05 | no | none |
| tokenizers | 0.23.3 | voice | Apache Software License | 2026-10-09 | yes | none |
| tqdm | 4.70.2 | voice | MPL-2.0 AND MIT | 2026-12-15 | no | none |
| truststore | 0.10.5 | voice | MIT | 2026-10-12 | no | none |
| typing-extensions | 4.16.0 | voice, Discord, soul MCP | PSF-2.0 | 2026-07-02 | no | none |
| typing-inspection | 0.4.5 | Discord, soul MCP | MIT | 2026-11-04 | no | none |
| urllib3 | 2.8.1 | base, Discord | MIT | 2026-12-15 | no | none |
| uvicorn | 0.58.0 | soul MCP | BSD-3-Clause | 2026-12-16 | no | none |
| yarl | 1.25.1 | Discord | Apache-2.0 | 2026-09-15 | yes | none |
| yt-dlp | 2026.12.12 | Discord | Unlicense | 2026-12-13 | no | none |
| zeroconf | 0.154.1 | base | LGPL-2.1-or-later | 2026-12-08 | yes | none |

## To know

1. **Pillow GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940):** a crash in `ImageMath` division. No fixed version exists yet. S.A.R.A.H. only opens screenshots and never uses `ImageMath`, so it is not affected. Lock again when a fix is out.
2. **openwakeword is pinned to 0.4.0** (April 2023). 0.6.0 needs `tflite-runtime`, which has no wheel for these Pythons, and `modules/audio/wake_word.py` is written for 0.4.0. It is old and unmaintained at this version: a replacement is worth looking for.
3. **Licences:** piper-tts is GPL-3.0-or-later, and the bundled openWakeWord models are CC BY-NC-SA 4.0 (not for commercial use). Fine for private use; decide before giving either to others. zeroconf is LGPL.
4. **piper-tts** renamed its module to `piper_tts`. `import piper` works until 2.0.
5. **Downloads at run time:** faster-whisper fetches its speech model from Hugging Face on first use, Playwright's browser is installed by hand, Piper voices are fetched by hand, and yt-dlp fetches the pages it is asked for.
6. **pyserial** is imported for robot hardware and is on no list: it is installed by hand (`modules/robotics/transport.py` says so).
