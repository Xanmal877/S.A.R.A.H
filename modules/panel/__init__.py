"""Her state and the owner's decisions in a browser on this computer only (#103)."""
import webbrowser

from modules.panel.server import PanelServer


def build(ctl, character: str, port: int = 0, **options) -> PanelServer:
    """`ctl` is the sarah_ctl module, so both use the same functions."""
    return PanelServer(port, lambda: {}, {}, **options)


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
