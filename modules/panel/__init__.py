"""Her state and the owner's decisions in a browser on this computer only (#103)."""
import webbrowser

from modules import audit_log
from modules.panel import views
from modules.panel.actions import ACTIONS
from modules.panel.server import PanelServer
from modules.soul.identity_state.identity_state import active_character_id


def build(ctl, character: str, port: int = 0, **options) -> PanelServer:
    """`ctl` is the sarah_ctl module, so both use the same functions."""
    def as_her(function, *args):
        active_character_id.set(character)  # each request has its own thread and context
        audit_log.acting.set("operator")
        return function(*args)

    actions = {name: (lambda body, act=act: as_her(act, ctl, character, body)) for name, act in ACTIONS.items()}
    return PanelServer(port, lambda: as_her(views.state, ctl, character), actions, **options)


def run(ctl, character: str, port: int, open_browser: bool) -> int:
    try:
        server = build(ctl, character, port)
    except (OSError, OverflowError) as e:
        print(f"Could not start the panel: {e}")
        return 1
    with server:
        print(f"Panel: {server.url}\nOnly this computer can reach it. The link signs in once. "
              "Ctrl+C ends it, as do 60 minutes without use.", flush=True)
        if open_browser:
            webbrowser.open(server.url)
        try:
            server.serve_until_idle()
        except KeyboardInterrupt:
            pass
    print("Panel closed.")
    return 0
