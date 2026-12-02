// SPDX-License-Identifier: MIT
#pragma once

#include <cstdint>

namespace openrr::pe {

// Tracks evaluation wall-clock intervals to reset stale temporal history after pauses/menus (> 250 ms).
// While offline diagnostic capture is active or when evaluation itself takes longer (note_eval_end),
// internal OpenRR latency is excluded so the next normal frame does not trigger a false reset, while
// genuine > 250 ms pauses immediately following capture still trigger a reset.
struct HistoryResetTracker {
    uint64_t last_eval_tick = 0;

    bool eval_stale_history(uint64_t now_tick, bool cap_busy) {
        const bool stale_history =
            !cap_busy && last_eval_tick != 0 && now_tick >= last_eval_tick && (now_tick - last_eval_tick) > 250u;
        last_eval_tick = now_tick;
        return stale_history;
    }

    bool should_reset_frame(bool game_reset, uint64_t now_tick, bool cap_busy) {
        const bool stale = eval_stale_history(now_tick, cap_busy);
        return game_reset || stale;
    }

    void note_eval_end(uint64_t end_tick) {
        if (end_tick >= last_eval_tick) last_eval_tick = end_tick;
    }
};

}  // namespace openrr::pe
