#pragma once

#include <filesystem>
#include <fstream>
#include <mutex>
#include <string>
#include <string_view>
#include <chrono>
#include <sstream>
#include <iomanip>

namespace logging {

inline std::string now_rfc3339_ms() {
  using namespace std::chrono;
  auto now = system_clock::now();
  auto ms = duration_cast<milliseconds>(now.time_since_epoch()) % 1000;
  std::time_t tt = system_clock::to_time_t(now);
  std::tm tm{};
#if defined(_WIN32)
  gmtime_s(&tm, &tt);
#else
  gmtime_r(&tt, &tm);
#endif
  char buf[64];
  std::snprintf(buf, sizeof(buf), "%04d-%02d-%02dT%02d:%02d:%02d.%03dZ",
                tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday,
                tm.tm_hour, tm.tm_min, tm.tm_sec, static_cast<int>(ms.count()));
  return std::string(buf);
}

class FileLogger {
 public:
  FileLogger() = default;
  explicit FileLogger(const std::string& path) { open(path); }

  bool open(const std::string& path) {
    std::lock_guard<std::mutex> lk(mu_);
    std::filesystem::path p(path);
    std::filesystem::create_directories(p.parent_path());
    // Truncate on open so each market start clears previous logs
    stream_.open(path, std::ios::out | std::ios::trunc);
    return static_cast<bool>(stream_);
  }

  void write(std::string_view line) {
    std::lock_guard<std::mutex> lk(mu_);
    if (!stream_.is_open()) return;
    stream_ << line << '\n';
    stream_.flush();
  }

 private:
  std::mutex mu_;
  std::ofstream stream_;
};

class LogManager {
 public:
  bool init(const std::string& dir,
            const std::string& comms_filename = "communications.log",
            const std::string& market_filename = "market.log",
            const std::string& trades_filename = "trades.csv") {
    namespace fs = std::filesystem;
    fs::create_directories(dir);
    const auto comms_path = (fs::path(dir) / comms_filename).string();
    const auto market_path = (fs::path(dir) / market_filename).string();
    const auto trades_path = (fs::path(dir) / trades_filename).string();
    bool ok = comms_.open(comms_path) && market_.open(market_path) && trades_.open(trades_path);
    if (ok) {
      // Write header for trades CSV
      trades_.write("ts_ns,sym,price,qty,maker_is_buy,taker_is_buy,maker_oid,taker_oid");
    }
    return ok;
  }

  void log_comms_in(int fd, const std::string& raw) {
    comms_.write("[" + now_rfc3339_ms() + "] IN fd=" + std::to_string(fd) + " " + raw);
  }
  void log_comms_out(int fd, const std::string& raw) {
    comms_.write("[" + now_rfc3339_ms() + "] OUT fd=" + std::to_string(fd) + " " + raw);
  }
  void log_broadcast(const std::string& raw) {
    comms_.write("[" + now_rfc3339_ms() + "] OUT broadcast " + raw);
  }

  void log_market(const std::string& msg) {
    market_.write("[" + now_rfc3339_ms() + "] " + msg);
  }

  void log_trade_csv(const std::string& csv_line) {
    trades_.write(csv_line);
  }

 private:
  FileLogger comms_;
  FileLogger market_;
  FileLogger trades_;
};

} // namespace logging
