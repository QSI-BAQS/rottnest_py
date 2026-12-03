'''
    Rotation parsing: Clifford angles must not become tagged Rz gates.

    Covers floating-point noise on S/Z exponents, mod-2 equivalent forms
    (1.5 = -0.5, -0.0 = 0), cirq.Rx/Ry/Rz with Clifford angles, and T angles
    sharing one tag whatever form they are written in.
'''
import math
import unittest

import cirq
import cabaliser.gates as cabaliser_gates

# Importing the parser first installs the patched cirq parsers; importing
# monkey_patchers.cirq_patcher directly hits a circular import.
import rottnest.input_parsers.cirq_parser  # noqa: F401
from rottnest.input_parsers.rz_tag_tracker import RzTagTracker

H, S, Sdag, Z, RZ = (cabaliser_gates.H, cabaliser_gates.S, cabaliser_gates.Sdag,
                     cabaliser_gates.Z, cabaliser_gates.RZ)


class _Recorder:
    '''Stands in for an OperationSequence and records what is appended.'''

    def __init__(self):
        self.ops = []

    def append(self, gate, *args):
        self.ops.append((gate, args))

    def gates(self):
        return [gate for gate, _ in self.ops]


class _Labels:
    def gets(self, *qubits):
        return tuple(range(len(qubits)))


def parse(operation):
    recorder, tracker = _Recorder(), RzTagTracker()
    operation.gate._parse_cabaliser(operation, recorder, _Labels(), tracker)
    return recorder, tracker


class RotationAngleTest(unittest.TestCase):

    q = cirq.LineQubit(0)

    def assertGates(self, operation, expected):
        recorder, tracker = parse(operation)
        self.assertEqual(recorder.gates(), expected, msg=repr(operation))
        self.assertEqual(tracker.n_rz_gates, expected.count(RZ), msg=repr(operation))

    def test_float_noise_cliffords(self):
        self.assertGates(cirq.Z(self.q) ** 0.49999999999999994, [S])
        self.assertGates(cirq.Z(self.q) ** 1.0000000000000002, [Z])
        self.assertGates(cirq.X(self.q) ** 0.49999999999999994, [H, S, H])
        self.assertGates(cirq.Y(self.q) ** -0.49999999999999994, [S, H, Sdag, H, Sdag])

    def test_mod_2_equivalents(self):
        self.assertGates(cirq.Z(self.q) ** 1.5, [Sdag])
        self.assertGates(cirq.Z(self.q) ** -1.0, [Z])
        self.assertGates(cirq.Z(self.q) ** 2.5, [S])

    def test_identity_appends_nothing(self):
        for operation in (cirq.Z(self.q) ** -0.0, cirq.Z(self.q) ** 2.0,
                          cirq.X(self.q) ** 0.0, cirq.Y(self.q) ** 2.0,
                          cirq.Ry(rads=0.0).on(self.q)):
            self.assertGates(operation, [])

    def test_rx_ry_rz_clifford_angles(self):
        self.assertGates(cirq.Rz(rads=math.pi / 2).on(self.q), [S])
        self.assertGates(cirq.Rx(rads=math.pi).on(self.q), [H, Z, H])
        self.assertGates(cirq.Ry(rads=-math.pi / 2).on(self.q), [S, H, Sdag, H, Sdag])

    def test_exact_cliffords_unchanged(self):
        self.assertGates(cirq.Z(self.q) ** 0.5, [S])
        self.assertGates(cirq.Z(self.q) ** -0.5, [Sdag])
        self.assertGates(cirq.XPowGate(exponent=1.0).on(self.q), [H, Z, H])

    def test_t_angles_share_a_tag(self):
        tracker = RzTagTracker()
        tags = set()
        for operation in (cirq.T(self.q), cirq.Z(self.q) ** 0.25,
                          cirq.Z(self.q) ** 0.25000000000000006, cirq.Z(self.q) ** -1.75,
                          cirq.Rz(rads=math.pi / 4).on(self.q)):
            recorder = _Recorder()
            operation.gate._parse_cabaliser(operation, recorder, _Labels(), tracker)
            self.assertEqual(recorder.gates(), [RZ], msg=repr(operation))
            tags.add(recorder.ops[0][1][1])
        self.assertEqual(len(tags), 1)
        self.assertEqual(tracker[tags.pop()], 0.25)

        recorder, tracker = parse(cirq.Z(self.q) ** -0.25)
        self.assertEqual(tracker[recorder.ops[0][1][1]], 1.75)

    def test_arbitrary_angles_untouched(self):
        for exponent in (0.3, -0.0135, 0.2449920102848201, 0.5 + 1e-9):
            recorder, tracker = parse(cirq.Z(self.q) ** exponent)
            self.assertEqual(recorder.gates(), [RZ])
            self.assertEqual(tracker[recorder.ops[0][1][1]], exponent)

        rads = 0.123
        recorder, tracker = parse(cirq.Rx(rads=rads).on(self.q))
        self.assertEqual(recorder.gates(), [H, RZ, H])
        self.assertEqual(tracker[recorder.ops[1][1][1]], rads / math.pi)


if __name__ == '__main__':
    unittest.main()
