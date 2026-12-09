from __future__ import annotations

import pytest

from evidencegraph_pipeline.semantic_atlas import (
    _pca_coordinates,
    generate_semantic_atlas,
)


def test_pca_coordinates_are_centered_and_repeatable() -> None:
    np = pytest.importorskip("numpy")
    vectors = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]

    coordinates = _pca_coordinates(vectors)

    assert coordinates == _pca_coordinates(vectors)
    assert len(coordinates) == 3
    assert all(np.isfinite(point).all() for point in coordinates)
    assert np.allclose(np.asarray(coordinates).mean(axis=0), [0.0, 0.0])


def test_pca_coordinates_handles_single_work_as_origin() -> None:
    pytest.importorskip("numpy")
    assert _pca_coordinates([[3.0, 4.0]]) == [(0.0, 0.0)]


def test_atlas_projection_rejects_unsafe_limits_before_database_access() -> None:
    with pytest.raises(ValueError, match="max_points"):
        generate_semantic_atlas("postgresql://unused", "release-1", max_points=1)


def test_atlas_projection_requires_valid_space_identifier() -> None:
    with pytest.raises(ValueError, match="SHA-256"):
        generate_semantic_atlas(
            "postgresql://unused",
            "release-1",
            embedding_space_id="not-a-hash",
        )
