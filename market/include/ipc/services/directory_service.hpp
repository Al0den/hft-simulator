// DirectoryService: helpers to build directory payloads from DirSymbol entries.
#pragma once

#include <string>
#include <cstdint>
#include <unordered_map>

namespace ipc::svc {

struct DirSymbolView {
    std::string sym;
    std::string tick;
    std::string min_qty;
    std::string lot;
    std::string status;
};

class DirectoryService {
  public:
    template <class MapLike> static std::string build_symbols_list_payload(uint64_t dir_seq, const MapLike &dir) {
        std::string payload;
        payload.reserve(256);
        payload += '{';
        payload += '"';
        payload += "dir_seq";
        payload += '"';
        payload += ':';
        payload += std::to_string(static_cast<unsigned long long>(dir_seq));
        payload += ',';
        payload += '"';
        payload += "symbols";
        payload += '"';
        payload += ':';
        payload += '[';
        bool first = true;
        for (const auto &kv : dir) {
            const auto &ds = kv.second;
            if (!first)
                payload += ',';
            first = false;
            payload += '{';
            payload += '"';
            payload += "sym";
            payload += '"';
            payload += ':';
            payload += '"';
            payload += ds.sym;
            payload += '"';
            payload += ',';
            payload += '"';
            payload += "tick";
            payload += '"';
            payload += ':';
            payload += '"';
            payload += ds.tick;
            payload += '"';
            payload += ',';
            payload += '"';
            payload += "min_qty";
            payload += '"';
            payload += ':';
            payload += '"';
            payload += ds.min_qty;
            payload += '"';
            payload += ',';
            payload += '"';
            payload += "lot";
            payload += '"';
            payload += ':';
            payload += '"';
            payload += ds.lot;
            payload += '"';
            payload += ',';
            payload += '"';
            payload += "status";
            payload += '"';
            payload += ':';
            payload += '"';
            payload += ds.status;
            payload += '"';
            // Derived fields for precise price/cash math
            payload += ',';
            payload += '"';
            payload += "tick_decimals";
            payload += '"';
            payload += ':';
            payload += std::to_string(ds.tick_decimals);
            payload += ',';
            payload += '"';
            payload += "cash_subunits_per_tick";
            payload += '"';
            payload += ':';
            payload += std::to_string(static_cast<long long>(ds.step_subunits));
            payload += '}';
        }
        payload += ']';
        payload += '}';
        return payload;
    }

    // Directory update payload with optional full symbol info, including tick decimals and cash subunits per tick.
    static std::string build_dir_update_payload(const std::string &change, uint64_t dir_seq, const std::string &sym,
                                                const std::string &tick, const std::string &min_qty, const std::string &lot,
                                                const std::string &status, int tick_decimals, long long cash_subunits_per_tick,
                                                bool include_full) {
        std::string s;
        s.reserve(256);
        s += '{';
        s += '"'; s += "dir_seq"; s += '"'; s += ':'; s += std::to_string(static_cast<unsigned long long>(dir_seq)); s += ',';
        s += '"'; s += "change"; s += '"'; s += ':'; s += '"'; s += change; s += '"'; s += ',';
        s += '"'; s += "symbol"; s += '"'; s += ':'; s += '{';
        s += '"'; s += "sym"; s += '"'; s += ':'; s += '"'; s += sym; s += '"';
        if (include_full) {
            s += ','; s += '"'; s += "tick"; s += '"'; s += ':'; s += '"'; s += tick; s += '"';
            s += ','; s += '"'; s += "min_qty"; s += '"'; s += ':'; s += '"'; s += min_qty; s += '"';
            s += ','; s += '"'; s += "lot"; s += '"'; s += ':'; s += '"'; s += lot; s += '"';
            s += ','; s += '"'; s += "status"; s += '"'; s += ':'; s += '"'; s += status; s += '"';
            s += ','; s += '"'; s += "tick_decimals"; s += '"'; s += ':'; s += std::to_string(tick_decimals);
            s += ','; s += '"'; s += "cash_subunits_per_tick"; s += '"'; s += ':'; s += std::to_string(cash_subunits_per_tick);
        }
        s += '}';
        s += '}';
        return s;
    }
};

} // namespace ipc::svc
