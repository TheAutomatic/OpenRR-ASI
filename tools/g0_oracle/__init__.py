"""G-0 3-Layer Offline Oracle for OpenRR (RDNA4 gfx1201 / gfx1200).

Layer 1: 0-GPU static pre-filter in an isolated git worktree with hash-invariance proof.
Layer 2: Anti-false-green 0-ULP hard gate (openrr_bench parity, test_asi_units, ovfl_stress 7/7, byte-level VRAM).
Layer 3: Quiet steady-clock 3xABBA Pareto scorer with upfront target lock, A/A noise floor, and JSONL/Markdown ledgers.
"""

__all__ = ["common", "layer1_static", "layer2_hard_gate", "layer3_pareto"]
