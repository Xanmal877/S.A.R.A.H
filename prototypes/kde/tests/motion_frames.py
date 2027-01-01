# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""Exercise the offline browser's normalized joints and transparent PNGs, not desktop pixels."""
import base64
from io import BytesIO
import unittest

import cairo

from prototypes.kde.rig import fixture_rig


class MotionFrames(unittest.TestCase):
    def frame(self, op, payload):
        row = self.send(op, payload)
        self.assertEqual((row['op'], row['status']), (op, 'completed'))
        image = cairo.ImageSurface.create_from_png(BytesIO(base64.b64decode(row.pop('frame'), validate=True)))
        self.assertEqual((image.get_width(), image.get_height(), image.get_format()), (192, 256, cairo.FORMAT_ARGB32))
        alpha = bytes(image.get_data())[3::4]
        self.assertGreater(alpha.count(255), 100)
        self.assertGreater(alpha.count(0), .9 * len(alpha))
        self.assertFalse(any(alpha[:192] + alpha[-192:] + alpha[::192] + alpha[191::192]))
        return row, alpha

    def ignore(self, op, payload):
        self.assertEqual(self.send(op, payload), dict(op=op, status='ignored'))

    def test_transitions(self):
        with fixture_rig(frames=True) as self.send:
            start = dict(id=3, step=0)
            seat = dict(id=4, x=1, y=0, z=0, width=1)
            self.ignore('stretch', dict(id=3, step=1))
            stretch = []
            for step in range(49):
                row, alpha = self.frame('stretch', dict(id=3, step=step))
                self.assertEqual((row['id'], row['step']), (3, step))
                self.assertIs(row['grounded'], True)
                stretch.append((row['handHeight'], alpha))
                if step == 24:
                    self.ignore('walk', start)
                    self.ignore('stretch', dict(id=4, step=25))
                    self.ignore('leave', dict(id=4))
                    self.ignore('recline', dict(t=.5))
                    self.ignore('sit', seat)
            self.assertLess(stretch[0][0], -.3)
            self.assertGreater(stretch[24][0], .1)
            self.assertGreater(len(set(alpha for _, alpha in stretch)), 16)
            self.assertEqual(stretch, stretch[::-1])
            self.assertEqual(self.send('leave', dict(id=3)), dict(op='leave', id=3, status='completed'))
            self.frame('sit', seat)
            self.ignore('stretch', start)
            self.ignore('recline', dict(t=0))
            self.assertEqual(self.send('release', None)['status'], 'completed')
            self.check_recline(start, seat)
            _, restored = self.frame('walk', start)
            self.assertEqual(restored, stretch[0][1])
            self.assertEqual(self.send('leave', dict(id=3))['status'], 'completed')
            print('Stretch: 49 grounded frames, wrist range', stretch[0][0], stretch[24][0])

    def check_recline(self, start, seat):
        poses = [self.frame('recline', dict(t=i / 24)) for i in range(25)]
        self.assertGreater(len({alpha for _, alpha in poses}), 20)
        self.assertGreater(poses[0][0]['head']['y'], 1)
        self.assertIn('hips', poses[12][0]['support'])
        for row, _ in poses[:13]:
            for ankle in ('left', 'right'):
                for axis in 'xyz':
                    self.assertAlmostEqual(row[ankle][axis], poses[0][0][ankle][axis], places=6)
        self.assertEqual(set(poses[-1][0]['support']), {'left', 'right', 'hips', 'chest', 'head'})
        self.assertAlmostEqual(poses[-1][0]['head']['y'], .03, places=6)
        for op, data in [('look', dict(yaw=1, pitch=1, t=1)), ('walk', start), ('stretch', start), ('sit', seat)]:
            self.ignore(op, data)
        for i in reversed(range(25)):
            row, alpha = self.frame('recline', dict(t=i / 24))
            self.assertEqual(row, poses[i][0])
            self.assertTrue(alpha == poses[i][1], f'reverse seek mismatch {i}')
        self.assertEqual(self.send('reset', None), dict(op='reset', status='completed'))
        print('Recline: 25 forward + 25 reverse, support and clear edges')


if __name__ == '__main__':
    unittest.main()
