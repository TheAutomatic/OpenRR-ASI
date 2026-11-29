#!/usr/bin/env bash
# Cross-compiles runtime/bench/openrr_vk_direct_bench.cpp -> <out>/openrr_vk_direct_bench.exe
# using MinGW-w64 + asi/build/vulkan_lazy.sh (zero static vulkan-1.dll import).
set -euo pipefail
cd -- "$(dirname -- "$0")/../.."

out=$(realpath -m -- "${1:-build/asi}")
mkdir -p -- "$out/vk_direct_lazy"

cxx=${OPENRR_MINGW:-x86_64-w64-mingw32-g++}
vk_inc="asi/third_party/vulkan/include"

"$cxx" -std=c++20 -O2 -DNDEBUG -I"$vk_inc" -Iruntime/include \
    -c runtime/bench/openrr_vk_direct_bench.cpp -o "$out/openrr_vk_direct_bench.o"

ldflags=(-static -static-libgcc -static-libstdc++)
bash asi/build/vulkan_lazy.sh "$out/vk_direct_lazy" "$cxx" -std=c++20 -O2 "$out/openrr_vk_direct_bench.o" "${ldflags[@]}"

"$cxx" -std=c++20 -O2 "$out/openrr_vk_direct_bench.o" \
    "$out/vk_direct_lazy/vulkan_lazy_s.o" "$out/vk_direct_lazy/vulkan_lazy_c.o" \
    "${ldflags[@]}" -o "$out/openrr_vk_direct_bench.exe"

echo "Built $out/openrr_vk_direct_bench.exe ($(stat -c %s "$out/openrr_vk_direct_bench.exe") bytes)"
