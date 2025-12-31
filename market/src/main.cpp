// Standalone market process with IPC over Unix Domain Sockets.

#include <atomic>
#include <chrono>
#include <csignal>
#include <cstdlib>
#include <iostream>
#include <thread>
#include <vector>

#include "engine.hpp"
#include "md_publisher.hpp"
#include "scheduler.hpp"
#include "net_model.hpp"
#include "ipc/communications_manager.hpp"

namespace {
std::atomic<bool> g_running{true};
void handle_signal(int) { g_running.store(false); }
}

int main(int argc, char** argv) {
  using namespace hft;

  std::signal(SIGINT, handle_signal);
  std::signal(SIGTERM, handle_signal);

  // Parse CLI options (minimal): --no-log, --log-dir <path>, --smp <policy>, --autofill
  bool no_log = false;
  std::string log_dir;
  std::string smp_policy;
  bool autofill = false;
  std::vector<std::string> args;
  args.reserve(static_cast<size_t>(argc));
  for (int i = 1; i < argc; ++i) args.emplace_back(argv[i]);
  for (const auto& a : args) {
    if (a == "--no-log") no_log = true;
    if (a == "--log-dir") {
      // next arg is the path
      // find index
      for (size_t i = 0; i + 1 < args.size(); ++i) {
        if (args[i] == "--log-dir") { log_dir = args[i+1]; break; }
      }
    } else if (a.rfind("--log-dir=", 0) == 0) {
      log_dir = a.substr(std::string("--log-dir=").size());
    }
    if (a == "--autofill") { autofill = true; }
    if (a.rfind("--smp=", 0) == 0) { smp_policy = a.substr(std::string("--smp=").size()); }
    if (a == "-h" || a == "--help") {
      std::cout << "Usage: market [--no-log] [--log-dir <path>] [--smp <policy>] [--autofill]\n"
                   "  --no-log            Disable all logging and CSV dumps\n"
                   "  --log-dir <path>    Write logs into <path> (default ./logs or $HFT_LOG_DIR)\n"
                   "  --smp <policy>      Self-match prevention: none|cancel_agg|cancel_passive|dec_cancel (default dec_cancel)\n"
                   "  --autofill          Enable simple contra autofill for demo/testing\n";
      return 0;
    }
  }

  if (!log_dir.empty()) {
    // Allow overriding via env for CommunicationsManager to pick up
    ::setenv("HFT_LOG_DIR", log_dir.c_str(), 1);
  }

  // Config (simple defaults; can be extended to CLI/env later)
  SymbolConfig sym{
      .id = 1,
      .name = "AAPL",
      .tick_size = 1,
      .min_price = 0,
      .max_price = 1'000'000,
      .tick_decimals = 2,
      .cash_subunits_per_tick = 1};

  Scheduler sched;
  MdPublisher md;
  Engine eng(sym, &md);

  // Simple latency model for client->exchange path
  NetModel net{&sched};
  net.client_to_exchange.base_ns = 200;
  net.client_to_exchange.jitter = [](){ return static_cast<Ns>(50); };
 
  // IPC Manager
  ipc::CommunicationsManager comms(sched, md, net, eng, "AAPL");
  // Optional runtime knobs
  if (!smp_policy.empty()) {
    if (smp_policy == "none") comms.set_smp_policy(hft::Book::SmpPolicy::None);
    else if (smp_policy == "cancel_agg") comms.set_smp_policy(hft::Book::SmpPolicy::CancelAggressive);
    else if (smp_policy == "cancel_passive") comms.set_smp_policy(hft::Book::SmpPolicy::CancelPassive);
    else comms.set_smp_policy(hft::Book::SmpPolicy::DecrementAndCancel);
  } else {
    comms.set_smp_policy(hft::Book::SmpPolicy::None);
  }
  if (autofill) {
    comms.set_autofill_enabled(true);
  }

  const auto env_or = [](const char* name, const std::string& fallback) {
    const char* v = std::getenv(name);
    return v ? std::string(v) : fallback;
  };

  const std::string cmd_path = env_or("HFT_CMD_SOCK", "/tmp/hft_cmd.sock");
  const std::string md_path  = env_or("HFT_MD_SOCK", "/tmp/hft_md.sock");
  if (!comms.start(cmd_path, md_path, !no_log)) {
    std::cerr << "Failed to bind UDS sockets (" << cmd_path << ", " << md_path << ")\n";
    return 1;
  }
  std::cout << "Market started. CMD=" << cmd_path << " MD=" << md_path;
  if (no_log) std::cout << " (logging disabled)";
  std::cout << "\n";

  while (g_running.load()) {
    comms.pump_once(5);
    std::this_thread::sleep_for(std::chrono::milliseconds(1));
  }

  std::cout << "Market shutting down.\n";
  comms.stop();
  return 0;
}
