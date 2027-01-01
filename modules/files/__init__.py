"""The folders the owner shares: find, search and read (#99), and write, move and bin where he
opens one for writing (#187)."""


def asked_to_write(text: str):
    """See modules/files/asking.py; imported late so that importing this package stays light."""
    from modules.files import asking

    return asking.asked_to_write(text)
