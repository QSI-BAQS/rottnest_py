'''
    cirq_parser
    Monkey patches cirq gate objects to inject
     a new _parse_cabaliser pseudo-slot method.
    Injects an identically named dispatch method
     in the gate_operation class.

    Provides an adapter class that ingests a
     cirq circuit as an iterable, carves out
     a graph-state compilable chunk as set by
     both memory and Rz count parameters and
     maintains iterator state.

    The patched method intentionally discards
     the self argument, and instead injects
     the gate_operation class, treating it as
     the class object. This method is used as
     gate_operations are compositional objects
     and the arguments of the operation are
     stored independently of the type of the
     gate.
    Monkey patching the gate type then loses
     the targets of the gate without also
     holding a reference to the gate_operation.
'''

from types import MethodType
from functools import partial

import cirq
import cabaliser.gates as cabaliser_gates
from cabaliser.operation_sequence import OperationSequence

from rottnest.input_parsers.qubit_label_tracker import QubitLabelTracker
from rottnest.input_parsers.rz_tag_tracker import RzTagTracker

from .default_hashes import cirq_hashes
from .pyliqtr_patcher import monkey_patch as pyliqtr_monkey_patch

from .cirq_single_qubit_measure import SingleQubitMeasure

MIN_SEQUENCE_LEN = 5

# Rotation exponents are in units of pi. An exponent within ANGLE_TOL of a multiple
# of 1/4 (mod 2) is read as exactly that multiple, so floating-point noise such as
# 0.49999999999999994 or 1.0000000000000002 still parses as S or Z, and equivalent
# forms such as 1.5 (= -0.5) or -0.0 are recognised.
ANGLE_TOL = 1e-12


def _eighth_turns(exponent):
    '''
    Returns k in 0..7 when exponent is k/4 (mod 2) to within ANGLE_TOL, else None.
    Even k are Clifford angles (I, S, Z, Sdag); odd k are T angles.
    Symbolic exponents return None.
    '''
    try:
        quarters = float(exponent) * 4
    except TypeError:
        return None
    k = round(quarters)
    if abs(quarters - k) > 4 * ANGLE_TOL:
        return None
    return k % 8


def _rz_exponent(exponent):
    '''
    Exponent an Rz is tagged with. T angles are snapped to exactly k/4 in [0, 2)
    so that equivalent T angles share one tag; any other angle is left as given.
    '''
    k = _eighth_turns(exponent)
    return exponent if k is None else k / 4

# Meeting interface spec
# This dict should always be empty
hash_function_patchers = {} | cirq_hashes.TARGETS


'''
    Patch cirq MeasurementGate (variadic) -> SingleQubitMeasure(s) for each qubit
'''
def cirq_measurement_decompose(self, qubits):
    for qubit in qubits:
        yield SingleQubitMeasure().on(qubit)

cirq.MeasurementGate._decompose_ = cirq_measurement_decompose


'''
Format for monkey patching:
    # gate parsing operation
    # number of qubits
    # number of gates
    # number of Rz gates
'''
def simple_operator(cabaliser_op):
    '''
    Simple operator wrapper
    Assumes a one-to-one correspondance between
     the underlying cirq object and the
     Cabaliser gate
    '''
    def _wrap(
        gate,  # Look...
        self,
        operation_sequence: OperationSequence,
        qubit_labels: QubitLabelTracker,
        rz_tags: RzTagTracker):

        operation_sequence.append(
            cabaliser_op,
            *qubit_labels.gets(*self.qubits)
        )
    return _wrap, 1

pauli_X = partial(simple_operator, cabaliser_gates.X)
pauli_Y = partial(simple_operator, cabaliser_gates.Y)
pauli_Z = partial(simple_operator, cabaliser_gates.Z)


def h_pow():
    '''
        Hadamard adapter
    '''
    def _wrap(
        _,  # Look...
        self,
        operation_sequence: OperationSequence,
        qubit_labels: QubitLabelTracker,
        rz_tags: RzTagTracker):

        if self.gate.exponent == 1.0:
            operation_sequence.append(
                cabaliser_gates.H,
                *qubit_labels.gets(*self.qubits)
            )
        else:
            operation_sequence.append(
                            cabaliser_gates.H,
                            *qubit_labels.gets(*self.qubits)
            )
            # TODO
            raise Exception("Not Implemented")
    return _wrap, 1


def X_to_Z(fn):
    '''
    Monadic transformer to map Z based operations to X based operations
    The monadic functions compile down efficiently in the clifford cache within cabaliser, leading to no real additional overheads if fn is clifford
    If fn is non-clifford (rz) then this is the expected behaviour
    '''
    def _wrap(self, operation_sequence, qubit_labels, rz_tags):
        operation_sequence.append(
            cabaliser_gates.H,
            *qubit_labels.gets(*self.qubits)
        )
        fn(self, operation_sequence, qubit_labels, rz_tags)
        operation_sequence.append(
            cabaliser_gates.H,
            *qubit_labels.gets(*self.qubits)
        )
    return _wrap

def Y_to_Z(fn):
    '''
    Monadic transformer to map Z based operations to Y based operations
    The monadic functions compile down efficiently in the clifford cache within cabaliser, leading to no real additional overheads if fn is clifford
    If fn is non-clifford (rz) then this is the expected behaviour
    '''
    def _wrap(self, operation_sequence, qubit_labels, rz_tags):
        operation_sequence.append(
            cabaliser_gates.S,
            *qubit_labels.gets(*self.qubits)
        )
        operation_sequence.append(
            cabaliser_gates.H,
            *qubit_labels.gets(*self.qubits)
        )

        fn(self, operation_sequence, qubit_labels, rz_tags)

        operation_sequence.append(
            cabaliser_gates.H,
            *qubit_labels.gets(*self.qubits)
        )
        operation_sequence.append(
            cabaliser_gates.Sdag,
            *qubit_labels.gets(*self.qubits)
        )
    return _wrap

def x_pow():
    '''
       x_pow adapter, also used for cirq.Rx
    '''
    def _wrap(
        _,  # Look...
        self,
        operation_sequence: OperationSequence,
        qubit_labels: QubitLabelTracker,
        rz_tags: RzTagTracker):

        fn = _z_rotation(self.gate.exponent)
        if fn is not _identity:
            X_to_Z(fn)(self, operation_sequence, qubit_labels, rz_tags)

    return _wrap, 3

def y_pow():
    '''
       y_pow adapter, also used for cirq.Ry
    '''
    def _wrap(
        _,  # Look...
        self,
        operation_sequence: OperationSequence,
        qubit_labels: QubitLabelTracker,
        rz_tags: RzTagTracker):

        fn = _z_rotation(self.gate.exponent)
        if fn is not _identity:
            Y_to_Z(fn)(self, operation_sequence, qubit_labels, rz_tags)

    return _wrap, 5

def _X_gate(self, operation_sequence, qubit_labels, rz_tags):
    '''
    Pauli X gate appender
    '''
    operation_sequence.append(
            cabaliser_gates.X,
            *qubit_labels.gets(*self.qubits)
        )

def _Y_gate(self, operation_sequence, qubit_labels, rz_tags):
    '''
    Pauli Y gate appender
    '''
    operation_sequence.append(
            cabaliser_gates.Y,
            *qubit_labels.gets(*self.qubits)
        )

def _Z_gate(self, operation_sequence, qubit_labels, rz_tags):
    '''
    Pauli Z gate appender
    '''
    operation_sequence.append(
            cabaliser_gates.Z,
            *qubit_labels.gets(*self.qubits)
        )

def _S_gate(self, operation_sequence, qubit_labels, rz_tags):
    '''
    Phase gate appender
    '''
    operation_sequence.append(
            cabaliser_gates.S,
            *qubit_labels.gets(*self.qubits)
        )

def _Sdag_gate(self, operation_sequence, qubit_labels, rz_tags):
    '''
    Inv Phase gate appender
    '''
    operation_sequence.append(
            cabaliser_gates.Sdag,
            *qubit_labels.gets(*self.qubits)
        )

def _rz_gate(self, operation_sequence, qubit_labels, rz_tags):
    '''
    Rz gate appender
    '''
    tag = rz_tags.get(_rz_exponent(self.gate.exponent), None)
    target = qubit_labels.gets(*self.qubits)[0]

    operation_sequence.append(
        cabaliser_gates.RZ,
        target, tag
    )

def _identity(self, operation_sequence, qubit_labels, rz_tags):
    '''
    Identity rotation: appends nothing
    '''

# Z rotations by k/4 (units of pi) for even k are Cliffords
_CLIFFORD_Z_ROTATIONS = {
    0: _identity,
    2: _S_gate,
    4: _Z_gate,
    6: _Sdag_gate,
}

def _z_rotation(exponent):
    '''
    Appender for a Z rotation by exponent (units of pi, mod 2).
    Clifford angles map to I, S, Z or Sdag; any other angle is an Rz.
    '''
    return _CLIFFORD_Z_ROTATIONS.get(_eighth_turns(exponent), _rz_gate)

def z_pow():
    '''
    z_pow appender, also used for cirq.Rz and cirq.T
    Maps to a Clifford for Clifford angles, otherwise an Rz
    '''
    def _wrap(
        gate,
        self,
        operation_sequence: OperationSequence,
        qubit_labels: QubitLabelTracker,
        rz_tags: RzTagTracker):

        fn = _z_rotation(self.gate.exponent)
        fn(self, operation_sequence, qubit_labels, rz_tags)

    return _wrap, 1

# cirq.Rx/Ry/Rz differ from X/Y/ZPowGate only by a global phase, and their exponent
# is rads / pi, so they share the same adapters (including the Clifford-angle checks).
rz = z_pow
rx = x_pow
ry = y_pow


def swap():
    '''
        SWAP gate
    '''
    def _wrap(
        gate,
        self,
        operation_sequence: OperationSequence,
        qubit_labels: QubitLabelTracker,
        rz_tags: RzTagTracker,
    ):
        t1, t2 = qubit_labels.gets(*self.qubits)

        if self.gate.exponent == 1.0:
            operation_sequence.append(
                cabaliser_gates.CNOT,
                t1, t2,
            )

            operation_sequence.append(
                cabaliser_gates.CNOT,
                t2, t1,
            )

            operation_sequence.append(
                cabaliser_gates.CNOT,
                t1, t2,
            )
        else:
            raise Exception("SWAP w/ exponent != 1.0 is unsupported")

    return _wrap, 3



def wrapper_fn():
    '''
        Strips classical control units
        Measurement operation should have occured before
    '''
    def _wrap(
        gate,
        self,
        operation_sequence: OperationSequence,
        qubit_labels: QubitLabelTracker,
        rz_tags: RzTagTracker):

        # Strip controls
        # TODO: Ensure that the Pauli frame tracking catches this
        operation = operation.without_classical_controls()
        return operation.gate._parse_cabaliser(operation, operation_sequence, qubit_labels, rz_tags)
    return _wrap, 1

# Not currently supported: non-standard angles on these gates
# TODO: Write up decompositions
cx_pow = partial(simple_operator, cabaliser_gates.CNOT)
cz_pow = partial(simple_operator, cabaliser_gates.CZ)

def __blank(*args, **kwargs):
    def _wrap(*args, **kwargs):
        return
    return _wrap, 0

# Monkey patching list
# These will all be injected into their associated cirq class objects
# Note that SingleQubitMeasure (custom, see cirq_single_qubit_measure.py) implements
# this interface natively and so doesn't require patching
known_gates = {
    cirq.ops.common_gates.HPowGate: h_pow,
    cirq.ops.common_gates.XPowGate: x_pow,
    cirq.ops.common_gates.YPowGate: y_pow,
    cirq.ops.common_gates.ZPowGate: z_pow,
    cirq.Rx: rx,
    cirq.Ry: ry,
    cirq.Rz: rz,
    cirq.ops.pauli_gates._PauliX: pauli_X,
    cirq.ops.pauli_gates._PauliY: pauli_Y,
    cirq.ops.pauli_gates._PauliZ: pauli_Z,
    cirq.ops.common_gates.CXPowGate: cx_pow,
    cirq.ops.common_gates.CZPowGate: cz_pow,
    cirq.T : rz,
    cirq.SwapPowGate: swap,
    cirq.ResetChannel: __blank,  # Delete from context
    cirq.ClassicallyControlledOperation: wrapper_fn, # Drop onto pauli tracker
    None.__class__: __blank, # I don't know why the classical operations kick up nones like this
}

def _parse_cabaliser(self, *args, **kwargs):
    '''
        Dispatch method for invoking _parse_cabaliser in the
        associated operation
    '''
    # self.gate hits the _ argument, while the second pass of self
    # intentionally passes a reference from the gate_operation class to the
    # operation class
    return self.gate._parse_cabaliser(self, *args, **kwargs)

def monkey_patch():
    '''
        Injects the parsers into the cirq objects
        Linters will complain about this
    '''
    parse_method = MethodType(_parse_cabaliser, cirq.ops.gate_operation.GateOperation)
    cirq.ops.gate_operation.GateOperation._parse_cabaliser = parse_method
    for gate_type, parser in known_gates.items():
        fn, n_gates = parser()
        bound_method = MethodType(fn, gate_type)

        if gate_type is not None.__class__:
            gate_type._parse_cabaliser = bound_method
            gate_type._n_cabaliser_ops = n_gates

# Perform the monkey patching
monkey_patch()
# Patch non-basis cirq objects
pyliqtr_monkey_patch(patchers=cirq_hashes.TARGETS)
