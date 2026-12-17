"""Automatic recommendations require residency; manual choices may spill."""

from __future__ import annotations

from aither_cli.local_runtime.catalog import recommended_entry, select_variant
from aither_cli.local_runtime.estimator import HardwareBudget

_GIB = 1 << 30


def _discrete(size_gb: int, ram_gb: int = 64) -> HardwareBudget:
    total = size_gb * _GIB
    margin = max(2 * _GIB, int(total * 0.09))
    return HardwareBudget(
        usable_vram_bytes=max(0, total - margin),
        total_device_bytes=total,
        ram_available_bytes=ram_gb * _GIB,
        uma=False,
    )


def _unified(size_gb: int) -> HardwareBudget:
    total = size_gb * _GIB
    return HardwareBudget(
        usable_vram_bytes=int(total * 0.80),
        total_device_bytes=total,
        ram_available_bytes=0,
        uma=True,
    )


def test_small_discrete_cards_have_no_automatic_recommendation():
    assert recommended_entry(_discrete(4)) is None
    assert recommended_entry(_unified(4)) is None


def test_consumer_laptop_hardware_recommends_zero_spill_compact_models():
    expected = [
        (_discrete(8), "qwen3.5-2b"),
        (_discrete(12), "qwen3.5-9b"),
        (_discrete(16), "qwen3.5-9b"),
        (_unified(8), "qwen3.5-2b"),
        (_unified(12), "qwen3.5-4b"),
        (_unified(16), "qwen3.5-9b"),
    ]
    for budget, model_id in expected:
        picked = recommended_entry(budget)
        assert picked is not None
        assert (picked[0].id, picked[1]) == (model_id, "best-quality-resident")
        choice = select_variant(picked[0], budget)
        assert choice is not None and choice.zero_spill


def test_24gb_discrete_card_recommends_resident_qwen_27b():
    picked = recommended_entry(_discrete(24))
    assert picked is not None
    assert (picked[0].id, picked[1]) == ("qwen3.8-27b", "best-quality-resident")
    choice = select_variant(picked[0], _discrete(24))
    assert choice is not None and choice.zero_spill


def test_spilled_model_remains_explicitly_browseable_on_16gb():
    from aither_cli.local_runtime.catalog import CATALOG

    entry = next(e for e in CATALOG if e.id == "qwen3.8-27b")
    choice = select_variant(entry, _discrete(16))
    assert choice is not None
    assert not choice.zero_spill
    picked = recommended_entry(_discrete(16))
    assert picked is not None and picked[0].id == "qwen3.5-9b"

    # When every fitting model spills, automatic recommendation still returns None.
    smallest = next(e for e in CATALOG if e.id == "qwen3.5-2b")
    spilled_small = select_variant(smallest, _discrete(4))
    assert spilled_small is not None and not spilled_small.zero_spill
    assert recommended_entry(_discrete(4)) is None


def test_unified_memory_policy_does_not_inherit_discrete_recommendations():
    # Discrete 24 GB recommends the 27B; unified 24 GB cannot fit it and picks resident 9B.
    picked_24 = recommended_entry(_unified(24))
    assert picked_24 is not None and picked_24[0].id == "qwen3.5-9b"
    # Discrete 12 GB recommends 9B; unified 12 GB keeps 20% headroom and picks resident 4B.
    picked_12 = recommended_entry(_unified(12))
    assert picked_12 is not None and picked_12[0].id == "qwen3.5-4b"
    # Unified 28 GB holds 27B resident, but UMA decode speed gates it below the floor.
    picked_28 = recommended_entry(_unified(28))
    assert picked_28 is not None and (picked_28[0].id, picked_28[1]) == ("qwen3.5-9b", "speed-gated-quality")
