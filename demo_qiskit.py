# /// script
# requires-python = ">=3.14"
# dependencies = ["qiskit>=2,<3"]
# ///
"""Analyze this two-qubit example with `uv run hafsm fpid demo.py`."""

from math import tau
from random import uniform

from qiskit import QuantumCircuit
from qiskit.circuit import ParameterVector
from qiskit.primitives import StatevectorEstimator
from qiskit.quantum_info import SparsePauliOp


def main() -> None:
    """Apply random rotations to a Bell pair and estimate the ZZ expectation."""
    theta = ParameterVector("theta", 2)
    circuit = QuantumCircuit(2)
    circuit.h(0)
    circuit.cx(0, 1)
    circuit.rx(theta[0], 0)
    circuit.ry(theta[1], 1)

    angles = [uniform(0, tau) for _ in theta]
    observable = SparsePauliOp("ZZ")
    estimator = StatevectorEstimator()
    job = estimator.run([(circuit, observable, angles)])
    expectation = float(job.result()[0].data.evs)

    print(f"RX = {angles[0]:.6f} rad, RY = {angles[1]:.6f} rad")
    print(f"<ZZ> = {expectation:.6f}")


if __name__ == "__main__":
    main()
