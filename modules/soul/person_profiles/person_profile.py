"""
Versioned per-character person profiles.

A character (Sarah, Tama, Saki, ...) keeps structured relationship profiles
for the people they know, keyed by *stable person IDs* (not display names,
which change and aren't unique). Each profile is written by one character and
isolated from every other character under
~/.sarah/state/{character_id}/person_profiles.json.

This is a sibling to identity_state (which holds facts about the character
themselves): person profiles hold facts about *specific people* from that
character's perspective - display name, relationship notes, preferences,
consent boundaries, and the provenance (source, confidence, recorded-at) of
each fact so beliefs are auditable rather than a flat text blob.

The store is deliberately simple and versioned:
  { "version": 1, "people": { "<stable_person_id>": {profile...} } }
So a later phase can migrate the shape without misreading old files. Unknown
versions fail closed (read as empty, never overwritten) rather than guessing at
a structure the code doesn't understand.
"""

from contextlib import contextmanager
import os
from datetime import datetime
from typing import Optional

from modules.memory import local_mark
from modules.memory.json_file_store import edit_json, load_json, state_dir
from modules.memory.semantic_memory import require_source_kind, source_kind_label
from modules.soul.identity_state import opinions as rules
from modules.soul.person_profiles import changes, notes, waiting

# Schema version for a person profile file. Bump and add a migration path
# (don't silently rewrite) if the on-disk shape ever changes.
PERSON_PROFILES_VERSION = 1

# Fact provenance keys every belief: where it came from, how confident we
# are, and when it was recorded, so a future fact can be reconsidered on
# better evidence instead of being indistinguishable from a guess.
FACT_SOURCE_KEYS = ("source",)


def _empty() -> dict:
    return {"version": PERSON_PROFILES_VERSION, "people": {}}


class PersonProfileStore:
    """Persistent, versioned person profiles for a single character.

    Layout:
      { "version": 1,
        "people": {
          "<person_id>": {
            "person_id": "<person_id>",
            "display_name": str,
            "relationship_notes": [{"note": str, "source": str, "source_kind": str, "confidence": float, "recorded_at": str}],
            "preferences": {"<pref_key>": {"value": str, "source": str, "source_kind": str, "confidence": float, "recorded_at": str}},
            "consent_boundaries": {"<boundary_key>": {"value": str, "source": str, "source_kind": str, "confidence": float, "recorded_at": str}},
            "provenance": ["<source_ref>"],
          }
        }
      }
    """

    _version = PERSON_PROFILES_VERSION

    def __init__(self, character_id: str = "sarah", storage_path: str = None):
        self.character_id = character_id
        self.storage_path = storage_path or os.path.join(
            state_dir(character_id), "person_profiles.json"
        )
        self.storage_path = os.path.expanduser(self.storage_path)

    # ── persistence ───────────────────────────────────────────────────
    def to_dict(self) -> dict:
        return load_json(self.storage_path, _empty())

    @property
    def _people(self) -> dict:
        return self.to_dict()["people"]

    @contextmanager
    def _edit(self, person_id: str):
        """Yield a person's latest committed profile (blank if new), then save it."""
        with edit_json(self.storage_path, _empty()) as state:
            new = person_id not in state["people"] and local_mark.stamp()
            profile = state["people"].setdefault(person_id, {
                "person_id": person_id,
                "display_name": "",
                "relationship_notes": [],
                "preferences": {},
                "consent_boundaries": {},
                "provenance": [],
                **({local_mark.FIELD: True} if new else {}),
            })
            before = changes.values(profile)
            yield profile
            changes.record(profile, before)

    # ── person lifecycle ─────────────────────────────────────────────
    def upsert_profile(
        self,
        person_id: str,
        display_name: str = None,
        source: str = "unknown",
        confidence: float = 0.5,
        source_kind: str = "inferred",
    ) -> dict:
        """Create a person profile if new, or update the display name on an
        existing one. Identity is by stable person_id (never display_name).

        Facts are attributed with the given source/confidence so updates are
        auditable rather than silently overwriting with no record of where
        the new value came from.
        """
        person_id = person_id.strip()
        if not person_id:
            raise ValueError("person_id must be a non-empty string")
        require_source_kind(source_kind)
        with self._edit(person_id) as profile:
            if display_name is not None and display_name.strip():
                record = {"value": display_name.strip(), "source": source, "source_kind": source_kind,
                          "confidence": self._clamp_confidence(confidence),
                          "recorded_at": datetime.now().isoformat(), **changes.told()}
                previous = {local_mark.FIELD: profile.get("name_local_only")}
                waiting.set_name(profile, local_mark.mark(record, previous))
            self._provenance(profile, source, source_kind, confidence,
                             datetime.now().isoformat())
        return profile

    def get_profile(self, person_id: str) -> Optional[dict]:
        """Return the profile dict for a person id, or None."""
        return self._people.get(person_id)

    def list_profiles(self) -> list:
        """Return metadata (id + display name) for every known person."""
        return [
            {"person_id": p["person_id"], "display_name": p.get("display_name", "")}
            for p in self._people.values()
        ]

    def forget_person(self, person_id: str) -> bool:
        """Erase the whole profile: notes, preferences, consent, events and familiarity."""
        if person_id not in self._people:
            return False
        with edit_json(self.storage_path, _empty()) as state:
            return state["people"].pop(person_id, None) is not None

    def erase_where(self, quoted) -> int:
        """Drop the relationship notes that quote something forgotten, and earlier or waiting values."""
        def stays(note):
            return not quoted(note["note"])

        if (all(all(map(stays, p.get("relationship_notes", []))) for p in self._people.values())
                and not any(p.get("waiting") or p.get("history") or p.get("preferences")
                            or p.get("changes") or p.get("consent_boundaries") for p in self._people.values())):
            return 0
        with edit_json(self.storage_path, _empty()) as state:
            removed = 0
            for profile in state["people"].values():
                kept = list(filter(stays, profile.get("relationship_notes", [])))
                removed += len(profile.get("relationship_notes", [])) - len(kept)
                profile["relationship_notes"] = kept
                waiting.erase(profile, quoted)
                changes.erase(profile, quoted)
        return removed

    # ── relationship notes ──────────────────────────────────────────
    def add_relationship_note(
        self,
        person_id: str,
        note: str,
        source: str = "unknown",
        confidence: float = 0.5,
        source_kind: str = "inferred",
    ) -> dict:
        """Add a sourced, timestamped relationship note to a person's profile.
        Returns the note record, or None when the owner removed or replaced these words."""
        require_source_kind(source_kind)
        record = {
            "note": note,
            "source": source,
            "source_kind": source_kind,
            "confidence": self._clamp_confidence(confidence),
            "recorded_at": datetime.now().isoformat(),
            "id": notes.new_id(),
        }
        with self._edit(person_id) as profile:
            if rules.was_removed(profile, "note", note):
                return None
            profile["relationship_notes"].append(local_mark.mark(record))
            self._provenance(profile, source, source_kind, confidence, record["recorded_at"])
        return dict(record)

    def change_note(self, number: str, text: str = None, expect: int = None, seen: tuple = None):
        """The operator corrects one note, or removes it when `text` is None."""
        with edit_json(self.storage_path, _empty()) as state:
            found = notes.change(state["people"], number, text, expect, seen)
        if found and text is None:
            from modules.memory import forget_record  # the memory stores import this package
            forget_record.note(self.character_id, "note", ident=number)
        return found

    # ── preferences / consent boundaries ─────────────────────────────
    def set_preference(
        self,
        person_id: str,
        pref_key: str,
        value: str,
        source: str = "unknown",
        confidence: float = 0.5,
        source_kind: str = "inferred",
    ) -> dict:
        """Record or update a person's preference. Keyed, so each preference
        is a discrete auditable fact rather than a blob of text."""
        require_source_kind(source_kind)
        record = {
            "value": value,
            "source": source,
            "source_kind": source_kind,
            "confidence": self._clamp_confidence(confidence),
            "recorded_at": datetime.now().isoformat(),
            **changes.told(),
        }
        with self._edit(person_id) as profile:
            previous = profile["preferences"].get(pref_key)
            record = local_mark.mark(record, previous)
            if previous and str(previous.get("value")) != str(value):
                waiting.replace(profile, "preferences", pref_key, record)
            else:
                waiting.doubt(previous, record)
                profile["preferences"][pref_key] = record
            self._provenance(profile, source, source_kind, confidence, record["recorded_at"])
        return dict(record)

    def set_consent_boundary(
        self,
        person_id: str,
        boundary_key: str,
        value: str,
        source: str = "unknown",
        confidence: float = 0.5,
        source_kind: str = "inferred",
    ) -> dict:
        """Record or update a person's consent boundary (e.g. what they've
        agreed to / declined). Boundary value is a discrete auditable fact."""
        require_source_kind(source_kind)
        record = {
            "value": value,
            "source": source,
            "source_kind": source_kind,
            "confidence": self._clamp_confidence(confidence),
            "recorded_at": datetime.now().isoformat(),
            **changes.told(),
        }
        with self._edit(person_id) as profile:
            previous = profile["consent_boundaries"].get(boundary_key)
            profile["consent_boundaries"][boundary_key] = local_mark.mark(record, previous)
            self._provenance(profile, source, source_kind, confidence, record["recorded_at"])
        return dict(record)

    # ── a model's changes ─────────────────────────────────────────────
    def offer(self, person_id: str, section: str, key: str, value: str, *, source: str,
              confidence: float, source_kind: str, said: bool, why: str = "") -> str:
        """A model's write to a preference, boundary or name (waiting.NAME). "" when it is in force,
        else why not yet. `said`: the runtime found the value in what the person said in this talk."""
        require_source_kind(source_kind)
        record = {"value": value, "source": source, "source_kind": source_kind,
                  "confidence": self._clamp_confidence(confidence),
                  "recorded_at": datetime.now().isoformat(), **changes.told(why)}
        with self._edit(person_id) as profile:
            if not said and changes.removed(profile, section, key, value):
                return "Not kept: the owner removed that. Only his own words bring it back."
            if section == waiting.NAME[0]:
                profile.setdefault(section, {})
            happened = waiting.write(profile, section, key, record, said)
            if section == waiting.NAME[0]:
                waiting.show_name(profile)
            if not happened:
                self._provenance(profile, source, source_kind, confidence, record["recorded_at"])
        return happened

    def decide(self, action: str, number: str, person_id: str = None, check=None) -> bool:
        """The owner's accept or decline of a waiting change, of that person's profile if named."""
        with edit_json(self.storage_path, _empty()) as state:
            for profile in state["people"].values() if check else ():
                check(profile)
            return any(_decided(profile, action, number) for person, profile in state["people"].items()
                       if person_id in (None, person))

    def get_preference(self, person_id: str, pref_key: str):
        profile = self._people.get(person_id, {})
        return dict(profile.get("preferences", {}).get(pref_key, {}))

    def get_consent_boundary(self, person_id: str, boundary_key: str):
        """A refusal under another name of this boundary holds."""
        rows = self._people.get(person_id, {}).get("consent_boundaries", {})
        return dict(rows.get(waiting.refused_as(rows, boundary_key) or boundary_key, {}))

    # ── helpers ───────────────────────────────────────────────────────
    @staticmethod
    def _clamp_confidence(confidence: float) -> float:
        try:
            c = float(confidence)
        except (TypeError, ValueError):
            return 0.5
        return max(0.0, min(1.0, c))

    @staticmethod
    def _provenance(profile: dict, source: str, source_kind: str, confidence: float,
                    recorded_at: str):
        """Append an audited fact line about who asserted what, when."""
        profile["provenance"].append(
            {
                "source": source,
                "source_kind": source_kind,
                "confidence": PersonProfileStore._clamp_confidence(confidence),
                "recorded_at": recorded_at,
            }
        )

    def summary(self, person_id: str) -> str:
        """A compact, human/LLM-readable summary of one person's profile.

        The stable person id is deliberately NOT shown to model-visible text
        unless no display name is known yet: ids are internal identity, and a
        display name (non-authoritative) is enough for the model to address
        the person. This keeps person ids out of prompts wherever possible.
        """
        profile = self._people.get(person_id)
        if profile is None:
            return ""
        named = self.shown_name(person_id)
        if named:
            lines = [f"Profile for {named}{local_mark.label({local_mark.FIELD: profile.get('name_local_only')})}"]
        else:
            lines = [f"Profile (no display name set)"]
        shown = local_mark.visible(profile.get("relationship_notes", []))
        if shown:
            lines.append(_note_line(shown[-1]))
        kept = shown.kept
        for field, heading in (("preferences", "Preferences"), ("consent_boundaries", "Consent boundaries")):
            held = {k: v if isinstance(v, dict) and "value" in v else {"value": "no (the record is not readable)"}
                    for k, v in profile.get(field, {}).items()}
            if field == "consent_boundaries":
                held = waiting.in_force({**waiting.not_yet(profile), **held})
            rows = local_mark.visible(held.items(), lambda item: item[1].get(local_mark.FIELD))
            kept += rows.kept
            if rows:
                lines.append(f"{heading}: " + "; ".join(
                    f"{k} = {v['value']}{' (unsure)' if v.get('unsure') else ''}{local_mark.label(v)}"
                    for k, v in rows))
        return local_mark.with_note("\n".join(lines), kept, "profile note", "profile notes")

    def shown_name(self, person_id: str) -> str:
        """The display name, or "" when there is none this reader may see."""
        profile = self._people.get(person_id) or {}
        if local_mark.hidden({local_mark.FIELD: profile.get("name_local_only")}):
            return ""
        if profile.get("name_local_only"):
            local_mark.turn_on()
        return profile.get("display_name") or ""


def _decided(profile, action, number) -> bool:
    before = changes.values(profile)
    found = waiting.decide(profile, action, number)
    if found:
        changes.record(profile, before)
    return found


def _note_line(note: dict) -> str:
    kind = source_kind_label(note.get("source_kind"))
    return (f"Recent relationship note: {note['note']} (confidence {note['confidence']}, "
            f"from {note['source']}, {kind}){local_mark.label(note)}")
