"""Spoken notes go into the operator's inbox. No model reads or rewrites them."""
from modules.inbox import store
from modules.redaction import redact


class InboxNotes:
    def __init__(self, character="sarah", person=store.OPERATOR):
        self.character, self.person = character, person

    def add(self, kind, text):
        """(item, True), or (the open item with the same words, False). No date is read from the words."""
        return store.add(self.character, self.person, redact(text), source="voice", kind=kind)

    def remove(self, item_id):
        store.change(self.character, self.person, item_id, {"state": "dropped"},
                     by="voice", only_from=("open",))

    def replace(self, item_id, text):
        store.change(self.character, self.person, item_id, {"text": redact(text)},
                     by="voice", only_from=("open",))
