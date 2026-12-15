# /// script
# requires-python = ">=3.14"
# dependencies = ["pennylane>=0.45,<1"]
# ///
"""Analyze this two-qubit example with `uv run hafsm fpid demo_pl.py`."""

from math import tau
from random import uniform

import pennylane as qml


@qml.qnode(qml.device("default.qubit", wires=2))
def circuit(theta: list[float]) -> qml.measurements.ExpectationMP:
    """Prepare a Bell pair, rotate each qubit, and measure the ZZ correlation."""
    qml.Hadamard(wires=0)
    qml.CNOT(wires=[0, 1])
    qml.RX(theta[0], wires=0)
    qml.RY(theta[1], wires=1)
    return qml.expval(qml.Z(0) @ qml.Z(1))


def main() -> None:
    """Apply random rotations to a Bell pair and estimate the ZZ expectation."""
    angles = [uniform(0, tau) for _ in range(2)]
    expectation = float(circuit(angles))

    print(f"RX = {angles[0]:.6f} rad, RY = {angles[1]:.6f} rad")
    print(f"<ZZ> = {expectation:.6f}")


if __name__ == "__main__":
    main()
