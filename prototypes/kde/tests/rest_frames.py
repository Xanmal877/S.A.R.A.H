# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""Measure the reversible rest visit on the fixed browser rig, without a compositor."""
import unittest

import motion_frames
from prototypes.kde.rig import fixture_rig


class RestFrames(unittest.TestCase):
    frame = motion_frames.MotionFrames.frame
    ignore = motion_frames.MotionFrames.ignore

    def test_rest(self):
        with fixture_rig(frames=True) as self.send:
            start = dict(id=7, step=0)
            self.ignore('rest', dict(id=7, step=1))
            poses = []
            for step in range(49):
                row, alpha = self.frame('rest', dict(id=7, step=step))
                self.assertEqual((row['id'], row['step']), (7, step))
                self.assertIs(row['grounded'], True)
                head, hips = row['headHeight'], row['hipHeight']
                self.assertGreaterEqual(min(head, hips), .03 - 1e-6)
                if step in (0, 48):
                    self.assertAlmostEqual(head, 1.59, places=6)
                    self.assertAlmostEqual(hips, .9, places=6)
                if 12 <= step <= 36:
                    self.assertAlmostEqual(hips, .03, places=6)
                if step == 24:
                    self.assertAlmostEqual(head, .03, places=6)
                    self.ignore('rest', dict(id=8, step=25))
                    self.ignore('leave', dict(id=8))
                    self.ignore('recline', dict(t=1))
                    self.ignore('reset', None)
                    self.ignore('walk', start)
                    self.ignore('stretch', start)
                poses.append((head, hips, alpha))
            self.assertTrue(poses == poses[::-1], 'asymmetric return to standing')
            self.assertGreater(len({alpha for _, _, alpha in poses}), 20)
            self.assertEqual(self.send('leave', dict(id=7)), dict(op='leave', id=7, status='completed'))
            manual, alpha = self.frame('recline', dict(t=0))
            self.assertTrue(alpha == poses[0][2], 'standing pose not restored')
            self.ignore('rest', start)
            self.assertEqual(self.send('reset', None)['status'], 'completed')
            print('49 grounded samples; standing/seated/supine head and hip heights:',
                  [poses[i][:2] for i in (0, 12, 24)])


if __name__ == '__main__':
    unittest.main()
