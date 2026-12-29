from pathlib import Path

from archscope.input_files import is_variable_input, variable_inputs


def test_variable_file_recognition_matches_read_order(tmp_path):
    ordered = [
        "terraform.tfvars",
        "terraform.tfvars.json",
        "01.auto.tfvars.json",
        "02.auto.tfvars",
        "02.auto.tfvars.json",
    ]
    for name in reversed(ordered + ["custom.tfvars", "extras.tfvars.json", "main.tf"]):
        (tmp_path / name).touch()
    assert [p.name for p in variable_inputs(tmp_path)] == ordered
    assert {p.name for p in tmp_path.iterdir() if is_variable_input(p)} == set(ordered)
    assert is_variable_input(Path("infra/TEST.AUTO.TFVARS")) == (Path("A") == Path("a"))


def test_variable_defaults_keep_explicit_read_error_checks(tmp_path):
    # A missing or broken default must reach the existing path checks in var_shapes.
    assert variable_inputs(tmp_path) == [
        tmp_path / "terraform.tfvars", tmp_path / "terraform.tfvars.json"
    ]
