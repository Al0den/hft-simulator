#pragma once

#include <string>
#include <unordered_map>
#include <vector>

// Minimal Unix Domain Socket server with nonblocking poll and newline framing.
// Designed for local IPC; no external deps.

namespace ipc {

struct LineMsg {
  int fd{ -1 };            // client fd source
  std::string line;        // a complete line without trailing '\n'
};

class UdsServer {
 public:
  UdsServer() = default;
  ~UdsServer();

  // Create a listener at `path`. If already exists, it is unlinked.
  // Returns true on success.
  bool listen(const std::string& path, int backlog = 64);

  // Close listener and all clients, unlink path.
  void close();

  // One poll iteration. Returns any complete lines read from clients.
  // timeout_ms: milliseconds to wait in poll().
  std::vector<LineMsg> poll_once(int timeout_ms);

  // Send data to a single client (appends a trailing '\n' if not present).
  void send_line(int fd, const std::string& line);

  // Broadcast to all connected clients.
  void broadcast_line(const std::string& line);

 private:
  struct Client { int fd{-1}; std::string inbuf; std::string outbuf; };

  int listen_fd_{-1};
  std::string path_;
  std::unordered_map<int, Client> clients_;

  void accept_new();
  void handle_readable(int fd, std::vector<LineMsg>& out);
  void handle_writable(int fd);
  void close_client(int fd);
};

} // namespace ipc

