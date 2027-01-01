"""One fixed-size diagnostic texture, never any screen content."""
import base64
from io import BytesIO
import struct

import probe
from prototypes.kde.presence import confirmed

WIDTH, HEIGHT = 192, 256
ANCHOR = 96, 160
PNG_HEADER = b'\x89PNG\r\n\x1a\n\0\0\0\rIHDR' + struct.pack('>IIBBBBB', WIDTH, HEIGHT, 8, 6, 0, 0, 0)


def decode(frame):
    if not isinstance(frame, str) or len(frame) > 272 * 1024:
        raise ValueError('missing or oversized diagnostic frame')
    raw = base64.b64decode(frame, validate=True)
    if not raw.startswith(PNG_HEADER):
        raise ValueError('expected a 192x256 RGBA8 PNG')
    surface = probe.cairo.ImageSurface.create_from_png(BytesIO(raw))
    if surface.get_format() != probe.cairo.FORMAT_ARGB32:
        raise ValueError('missing alpha')
    alpha = bytes(surface.get_data())[3::4]  # little-endian ARGB32 on the x86-64 test host
    if alpha.count(0) <= WIDTH * HEIGHT * .9 or alpha.count(255) < 100:
        raise ValueError('missing diagnostic silhouette')
    return surface


class FrameLayer(probe.Marker):
    def __init__(self, monitor):
        self.texture = None
        self.frames = self.painted = 0
        super().__init__(monitor, lambda: False)
        self.window.set_size_request(WIDTH, HEIGHT)
        self.window.set_default_size(WIDTH, HEIGHT)
        self.window.input_shape_combine_region(probe.cairo.Region())

    def clear(self):
        self.texture = None
        self.place(None)

    def receive(self, op, ledge, receipt):
        self.texture = None
        frame = receipt.pop('frame', None)
        if op in ('sit', 'follow') and confirmed(receipt, op, ledge):
            self.texture = decode(frame)
            self.frames += 1
        elif frame is not None:
            raise ValueError('frame provided without measured contact')

    def draw(self, window, context):
        if self.texture is None:
            context.set_operator(probe.cairo.OPERATOR_CLEAR)
        else:
            context.set_operator(probe.cairo.OPERATOR_SOURCE)
            context.set_source_surface(self.texture, 0, 0)
        context.paint()
        if self.texture is not None and window.get_mapped():
            self.painted = self.frames
        return True

    def position(self, attachment, bounds):
        if self.texture is None or attachment.rect is None or attachment.selected != attachment.target:
            return None
        x, y, width, _ = attachment.rect
        left, top = round(x + width / 2) - ANCHOR[0], round(y) - ANCHOR[1]
        if not (0 <= left <= bounds.width - WIDTH and 0 <= top <= bounds.height - HEIGHT):
            raise ValueError('diagnostic frame would be clipped')
        return left, top

    def check_draw(self):
        if self.frames != self.painted or not self.frames:
            raise RuntimeError('latest frame not painted')
        if (self.window.get_allocated_width(), self.window.get_allocated_height()) != (WIDTH, HEIGHT):
            raise RuntimeError('unexpected GTK allocation')
        if self.window.is_active() or self.window.get_accept_focus():
            raise RuntimeError('the body took focus')
