// Plasma 6. The disposable runner prepends probeConfig before loading this file.
// Only a newly mapped, per-run fixture can be acquired; no workspace enumeration.
(function () {
    if (typeof probeConfig === 'undefined' ||
        !/^:[0-9]+\.[0-9]+$/.test(probeConfig.destination) ||
        !/^org\.sarah\.KdeFixture\.run[0-9a-f]{32}$/.test(probeConfig.fixture) ||
        !Number.isFinite(probeConfig.deadline) || probeConfig.deadline <= Date.now() ||
        probeConfig.deadline > Date.now() + 120000) {
        return;
    }

    let target = null;
    let id = 0;
    let last = '';
    let hooks = [];

    function send(event) {
        if (Date.now() >= probeConfig.deadline) return;
        const payload = JSON.stringify(event);
        if (payload === last) return;
        last = payload;
        callDBus(probeConfig.destination, '/org/sarah/KdeProbe', 'org.sarah.KdeProbe', 'Event', payload);
    }

    function lose() {
        for (const signal of hooks) signal.disconnect(update);
        hooks = [];
        target = null;
        send({event: 'lost', id: id});
    }

    function update() {
        if (Date.now() >= probeConfig.deadline) return;
        if (target.resourceClass !== probeConfig.fixture) {
            lose();
        } else if (target.minimized) {
            send({event: 'hidden', id: id});
        } else {
            const g = target.frameGeometry;
            const rect = [g.x, g.y, g.width, g.height];
            if (rect.every(Number.isFinite) && g.width > 0 && g.height > 0) {
                send({event: 'frame', id: id, rect: rect});
            } else {
                send({event: 'hidden', id: id});
            }
        }
    }

    workspace.windowAdded.connect(function (window) {
        if (Date.now() >= probeConfig.deadline || target || !window.normalWindow ||
            window.resourceClass !== probeConfig.fixture) return;
        target = window;
        id += 1;
        hooks = [window.frameGeometryChanged, window.minimizedChanged, window.windowClassChanged];
        for (const signal of hooks) signal.connect(update);
        update();
    });
    workspace.windowRemoved.connect(function (window) {
        if (target === window) lose();
    });
    send({event: 'ready'});
})();
