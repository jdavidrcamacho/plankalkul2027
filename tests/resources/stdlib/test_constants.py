import pytest

from plankalkul import execute, load_module


def test_standard_math_trigonometry_imports_use_shared_pi():
    source = load_module("""
        IMPORT 'lib/math' {Sin=>S; Cos=>C; Tan=>T}
        IMPORT 'lib/constants' {Pi=>Pi}
        FUNC Main()=>(R0[:f],R1[:f],R2[:f]){
            Pi=>Z0[:f]
            S(Z0[:f]/6)=>R0[:f] C(Z0[:f]/3)=>R1[:f] T(Z0[:f]/4)=>R2[:f]
        }
    """)
    assert execute(source)[1] == pytest.approx([0.5, 0.5, 1.0], abs=2e-15)
