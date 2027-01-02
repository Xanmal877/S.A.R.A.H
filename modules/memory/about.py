"""What any memory a reader returns can be asked (#195). A view over the stores; nothing is rewritten."""
from modules.memory import local_mark
from modules.memory.semantic_memory import source_kind_label


def about(record: dict) -> dict:
    """source, time, subject, method, confidence and visibility of a fact or an episode."""
    fact = "fact_id" in record
    if fact:
        episode = record.get("source_episode_id")
        source = record.get("source_note") or (f"episode #{episode}" if episode else "not recorded")
    else:
        source = record.get("source") or "not recorded"
    return {
        "source": source,
        "time": record.get("created_at" if fact else "recorded_at"),
        "subject": {"about": record.get("topic") if fact else record.get("kind"),
                    "person": record.get("person_id"), "project": record.get("project")},
        "method": source_kind_label(record.get("source_kind")),
        "confidence": record.get("confidence"),
        "visibility": "this computer only" if record.get(local_mark.FIELD) else "any model she uses",
    }
