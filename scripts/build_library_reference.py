"""Build the complete standard-library reference used by the English PDF guide."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from plankalkul import ast, execute, load_package, parse_source
from plankalkul.typecheck import ValueType

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "documentation"
STDLIB = ROOT / "plankalkul" / "resources" / "stdlib"
MODULES = (
    "lists",
    "sorting",
    "strings",
    "sets",
    "geometry",
    "math",
    "statistics",
    "linear-algebra",
    "constants",
)


def code(text: str) -> str:
    """Escape a code fragment for LaTeX, allowing long plan names to wrap."""
    escaped = tex(text).replace("'", r"\textquotesingle{}")
    escaped = escaped.replace('"', r"\textquotedbl{}")
    escaped = re.sub(r"(?<=[a-z])(?=[A-Z])", r"\\allowbreak{}", escaped)
    return r"\code{" + escaped + "}"


def tex(text: str) -> str:
    """Escape plain text for LaTeX without changing the displayed content."""
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
        "<": r"\textless{}",
        ">": r"\textgreater{}",
    }
    return "".join(replacements.get(char, char) for char in text)


def example_value(value: Any) -> Any:
    """Decode JSON examples, using {"set": [...]} for explicit set values."""
    if isinstance(value, dict) and set(value) == {"set"}:
        return {example_value(item) for item in value["set"]}
    if isinstance(value, list):
        return [example_value(item) for item in value]
    return value


def literal(value: Any) -> str:
    """Render examples as readable argument values with twelve significant digits."""
    value = example_value(value)
    if isinstance(value, set):
        return "{" + ", ".join(sorted(literal(item) for item in value)) + "}"
    if isinstance(value, float):
        return format(value, ".12g")
    if isinstance(value, list):
        return "[" + ", ".join(literal(item) for item in value) + "]"
    return repr(value)


def interface(variable: ast.Variable) -> str:
    """Read a declared register type from the source AST."""
    return str(ValueType.from_ref(variable.accesses[-1].type))


def reference_outputs() -> dict[Path, str]:
    """Render the complete English LaTeX reference from source plans.

    Returns:
        Output paths mapped to their deterministic UTF-8 text.

    Raises:
        ValueError: If examples are missing, duplicated, or have the wrong arity.
    """
    examples = json.loads((ROOT / "scripts" / "library-examples.json").read_text())
    by_plan = {(row["module"], row["plan"]): row for row in examples}
    if len(by_plan) != len(examples):
        raise ValueError("duplicate library example")
    plans = {
        module: [
            plan
            for plan in parse_source((STDLIB / f"{module}.plkk").read_text()).plans
            if plan.kind != "PLAN"
        ]
        for module in MODULES
    }
    expected = {
        (module, plan.name)
        for module in MODULES
        if module != "constants"
        for plan in plans[module]
    }
    if set(by_plan) != expected:
        raise ValueError(
            f"library example coverage mismatch: {set(by_plan) ^ expected}"
        )
    latex: list[str] = []
    for module in MODULES[:-1]:
        latex.append(r"\subsubsection{" + code(f"lib/{module}") + "}")
        for plan in plans[module]:
            row = by_plan[module, plan.name]
            labels = row["parameters_en"]
            if len(labels) != len(plan.inputs) or len(row["inputs"]) != len(
                plan.inputs
            ):
                raise ValueError(f"wrong input count for {module}/{plan.name}")
            result = interface(plan.outputs[0])
            example = ", ".join(literal(item) for item in row["inputs"])
            answer = literal(row["expected"])
            latex += [
                r"\paragraph{" + code(plan.name) + "}",
                tex(row["description_en"]),
                r"\begin{itemize}",
            ]
            for variable, label in zip(plan.inputs, labels):
                latex.append(
                    r"\item "
                    + code(variable.name)
                    + ": "
                    + tex(label)
                    + " ("
                    + code(interface(variable))
                    + ")."
                )
            latex += [
                r"\item " + code("R0") + ": " + code(result) + ".",
                r"\end{itemize}",
                "Example input: "
                + code(example)
                + r". $\Rightarrow$ "
                + code(answer)
                + ".",
                "",
            ]
    units = {
        "SpeedLight": "m/s",
        "PlanckConstant": "J s",
        "ReducedPlanckConstant": "J s",
        "BoltzmannConstant": "J/K",
        "GravitationalConstant": "m^3 kg^-1 s^-2",
        "CosmologicalConstantPlanck": "m^-2",
        "CosmologicalConstantLambdaCDM": "m^-2",
        "StefanBoltzmannConstant": "W m^-2 K^-4",
        "FirstRadiationConstant": "W m^2",
        "FirstRadiationConstantSpectralRadiance": "W m^2 sr^-1",
        "SecondRadiationConstant": "m K",
        "WienWavelengthDisplacementConstant": "m K",
        "WienFrequencyDisplacementConstant": "Hz K^-1",
        "WienEntropyDisplacementConstant": "m K",
        "ElementaryCharge": "C",
        "ConductanceQuantum": "S",
        "InverseConductanceQuantum": "ohm",
        "VonKlitzingConstant": "ohm",
        "JosephsonConstant": "Hz V^-1",
        "MagneticFluxQuantum": "Wb",
        "FineStructureConstant": "1",
        "InverseFineStructureConstant": "1",
        "VacuumMagneticPermeability": "N A^-2",
        "VacuumImpedance": "ohm",
        "VacuumElectricPermittivity": "F m^-1",
        "ElectronMass": "kg",
        "MuonMass": "kg",
        "TauMass": "kg",
        "ProtonMass": "kg",
        "NeutronMass": "kg",
        "ProtonElectronMassRatio": "1",
        "WZMassRatio": "1",
        "WeakMixingAngleSinSquared": "1",
        "WeakMixingAngleSinSquaredMSBar": "1",
        "WeakMixingAngleSinSquaredEffective": "1",
        "ElectronGFactor": "1",
        "MuonGFactor": "1",
        "ProtonGFactor": "1",
        "QuantumOfCirculation": "m^2 s^-1",
        "BohrMagneton": "J T^-1",
        "NuclearMagneton": "J T^-1",
        "ClassicalElectronRadius": "m",
        "ThomsonCrossSection": "m^2",
        "BohrRadius": "m",
        "RydbergConstant": "m^-1",
        "RydbergEnergy": "J",
        "HartreeEnergy": "J",
        "FermiCouplingConstant": "GeV^-2",
        "AvogadroConstant": "mol^-1",
        "MolarGasConstant": "J mol^-1 K^-1",
        "FaradayConstant": "C mol^-1",
        "MolarPlanckConstant": "J s mol^-1",
        "Carbon12MolarMass": "kg mol^-1",
        "AtomicMassConstant": "kg",
        "MolarMassConstant": "kg mol^-1",
        "SiliconMolarVolume": "m^3 mol^-1",
        "Cesium133HyperfineTransitionFrequency": "Hz",
    }
    constants = load_package("plankalkul", "resources/stdlib/constants")
    latex += [
        r"\subsubsection{" + code("lib/constants") + "}",
        "Every constant plan (CONS) takes no inputs and returns " + code("R0: f") + ".",
        "Reading Name without parentheses returns the table value. "
        "Units are descriptive.",
        r"\begin{longtable}{p{0.49\textwidth}p{0.25\textwidth}p{0.16\textwidth}}",
        r"\toprule",
        "Constant plan & Output & Units" + r" \\",
        r"\midrule\endhead",
    ]
    for plan in plans["constants"]:
        value = literal(execute(constants, plan=plan.name)[1][0])
        unit = units.get(
            plan.name, "rad" if plan.name in {"GoldenAngle", "MagicAngle"} else "1"
        )
        if unit == "dimensionless":
            unit = "1"
        latex.append(code(plan.name) + " & " + code(value) + " & " + tex(unit) + r" \\")
    latex += [r"\bottomrule", r"\end{longtable}", ""]
    return {
        DOCS / "library-reference-eng.tex": "\n".join(latex),
    }


def main() -> int:
    """Write references, or return a failure when checked references are stale."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="check without writing")
    arguments = parser.parse_args()
    stale = []
    for path, content in reference_outputs().items():
        if arguments.check:
            if not path.exists() or path.read_text() != content:
                stale.append(str(path.relative_to(ROOT)))
        else:
            path.write_text(content, encoding="utf-8")
    if stale:
        print("Stale library reference: " + ", ".join(stale))
        return 1
    print(
        "Library reference checked."
        if arguments.check
        else "Library reference written."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
