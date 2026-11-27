import json

import pytest


def test_dataset_files_share_one_relative_path_contract(tmp_path):
    from egra_core.dataset import dataset_path

    assert dataset_path(tmp_path, "A24/input.csv") == tmp_path / "A24" / "input.csv"
    for value in (None, "", "  ", ".", "../outside", str(tmp_path / "absolute.csv")):
        with pytest.raises(ValueError):
            dataset_path(tmp_path, value)


@pytest.mark.parametrize("movement", [23, ["frame.png"], [{"time_s": "today", "path": "frame.png"}],
                                     [{"time_s": -1, "path": "frame.png"}]])
def test_manifest_checks_the_shape_of_optional_movement_frames(tmp_path, movement):
    from egra_core.main import read_manifest

    case = {"case_id": "A24", "source_kind": "synthetic", "movement_frames": movement}
    (tmp_path / "manifest.json").write_text(json.dumps([case]), encoding="utf-8")
    with pytest.raises(ValueError, match="movement"):
        read_manifest(tmp_path)
