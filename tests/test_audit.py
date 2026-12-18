from pathlib import Path

import pytest

from qexport_audit.audit import Series, compare_points, read_contract


def spec(*, select=(), atol=0, rtol=0):
    return Series("current", "i", (("voltage", "v"),), select, atol, rtol)


def units(source, axis):
    return {"units": {"current": source, "voltage": axis}}


def export_units(dest, axis):
    return {"units": {"i": dest, "v": axis}}


def test_reordering_is_not_loss():
    old = [((20,), 1.5), ((30,), 1.8)]
    new = list(reversed(old))
    result = compare_points(old, new, spec())
    assert result["status"] == "pass"
    assert result["counts"] == {"matched": 2}


def test_axis_values_not_row_positions():
    old = [((20,), 1.5), ((30,), 1.8)]
    new = [((0,), 1.5), ((1,), 1.8)]
    result = compare_points(old, new, spec(), show_details=True)
    assert result["status"] == "discrepancy"
    assert result["counts"] == {"missing_observation": 2, "unexpected_coordinate": 2}
    assert all("coordinates_in_contract_order" in f for f in result["examples"])
    assert "examples" not in compare_points(old, new, spec())


def test_missing_is_different_from_real_zero():
    old = [((20,), 0), ((40,), 9)]
    new = [((20,), None), ((30,), None), ((40,), 9)]
    assert compare_points(old, new, spec())["counts"] == {"missing_observation": 1, "matched": 1}


def test_irrelevant_padding_not_a_false_error():
    old = [((20,), 0)]
    new = [((20,), 0), ((30,), None)]
    assert compare_points(old, new, spec())["status"] == "pass"


def test_duplicate_keys_leave_unverified_order():
    old = [((20,), 5), ((20,), 6)]
    assert compare_points(old, old, spec())["status"] == "inconclusive"


def test_cannot_pass_empty_native_selection():
    result = compare_points([((15,), 2)], [], spec(select=(("voltage", (1,)),)))
    assert result["status"] == "inconclusive"


def test_accept_explicit_subset_only():
    old = [((20,), 1), ((30,), 2)]
    new = [((30,), 2)]
    assert compare_points(old, new, spec())["status"] == "discrepancy"
    result = compare_points(old, new, spec(select=(("voltage", (30,)),)))
    assert result["status"] == "pass"
    assert result["excluded_source_points"] == 1


def test_subset_cannot_hide_missing_requested_coordinate_by_having_any_match():
    old = [((20,), 1), ((30,), 2)]
    result = compare_points(old, old, spec(select=(("voltage", (20, 30, 40)),)))
    assert result["status"] == "inconclusive"


def test_large_integer_difference_does_not_disappear():
    old = [((20,), 2**60)]
    new = [((20,), 2**60 + 1)]
    assert compare_points(old, new, spec())["counts"]["changed_value"] == 1
    assert compare_points(old, new, spec(atol=1))["status"] == "pass"


def test_source_nan_is_not_proof_of_export_loss():
    result = compare_points([((20,), None)], [((20,), None)], spec())
    assert result["status"] == "inconclusive"


def test_explicit_units_difference_is_a_discrepancy_even_when_values_match():
    points = [((20,), 4)]
    result = compare_points(points, points, spec(), units("A", "V"), export_units("A", "mV"))
    assert result["status"] == "discrepancy"
    assert result["counts"]["unit_label_changed"] == 1


def test_missing_units_on_one_side_not_verified():
    points = [((20,), 4)]
    result = compare_points(points, points, spec(), units("A", "V"), export_units(None, "V"))
    assert result["status"] == "inconclusive"


def test_reject_duplicate_json_keys(tmp_path: Path):
    path = tmp_path / "contract.json"
    path.write_text('{"schema":1, "schema":2, "series":[]}')
    with pytest.raises(ValueError):
        read_contract(path)


def test_reject_two_native_variables_comparing_to_one_export_name(tmp_path: Path):
    path = tmp_path / "contract.json"
    path.write_text('{"schema":1,"series":[{"source":"a","export":"x","coordinates":{"v":"v"}},{"source":"b","export":"x","coordinates":{"v":"v"}}]}')
    with pytest.raises(ValueError):
        read_contract(path)
