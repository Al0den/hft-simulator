#include "ipc/uds_server.hpp"

#include <sys/socket.h>
#include <sys/un.h>
#include <fcntl.h>
#include <unistd.h>
#include <poll.h>
#include <cstring>

namespace ipc {

static inline bool set_nonblock(int fd) {
  int flags = fcntl(fd, F_GETFL, 0);
  if (flags == -1) return false;
  return fcntl(fd, F_SETFL, flags | O_NONBLOCK) != -1;
}

UdsServer::~UdsServer() { close(); }

bool UdsServer::listen(const std::string& path, int backlog) {
  close();
  listen_fd_ = ::socket(AF_UNIX, SOCK_STREAM, 0);
  if (listen_fd_ < 0) return false;
  set_nonblock(listen_fd_);

  struct sockaddr_un addr; std::memset(&addr, 0, sizeof(addr));
  addr.sun_family = AF_UNIX;
  std::snprintf(addr.sun_path, sizeof(addr.sun_path), "%s", path.c_str());
  // Remove any stale path
  ::unlink(addr.sun_path);
  if (::bind(listen_fd_, (struct sockaddr*)&addr, sizeof(addr)) < 0) {
    ::close(listen_fd_); listen_fd_ = -1; return false;
  }
  if (::listen(listen_fd_, backlog) < 0) {
    ::unlink(addr.sun_path); ::close(listen_fd_); listen_fd_ = -1; return false;
  }
  path_ = path;
  return true;
}

void UdsServer::close() {
  for (auto it = clients_.begin(); it != clients_.end(); ++it) {
    ::close(it->first);
  }
  clients_.clear();
  if (listen_fd_ >= 0) { ::close(listen_fd_); listen_fd_ = -1; }
  if (!path_.empty()) { ::unlink(path_.c_str()); path_.clear(); }
}

void UdsServer::accept_new() {
  for (;;) {
    int cfd = ::accept(listen_fd_, nullptr, nullptr);
    if (cfd < 0) {
      if (errno == EAGAIN || errno == EWOULDBLOCK) break;
      break;
    }
    set_nonblock(cfd);
    clients_.emplace(cfd, Client{cfd, std::string(), std::string()});
  }
}

void UdsServer::handle_readable(int fd, std::vector<LineMsg>& out) {
  auto it = clients_.find(fd);
  if (it == clients_.end()) return;
  char buf[4096];
  for (;;) {
    ssize_t n = ::read(fd, buf, sizeof(buf));
    if (n > 0) {
      it->second.inbuf.append(buf, static_cast<size_t>(n));
      // Extract complete lines
      size_t pos = 0;
      for (;;) {
        size_t nl = it->second.inbuf.find('\n', pos);
        if (nl == std::string::npos) break;
        std::string line = it->second.inbuf.substr(pos, nl - pos);
        out.push_back(LineMsg{fd, line});
        pos = nl + 1;
      }
      if (pos > 0) it->second.inbuf.erase(0, pos);
    } else if (n == 0) {
      // peer closed
      close_client(fd);
      break;
    } else {
      if (errno == EAGAIN || errno == EWOULDBLOCK) break;
      close_client(fd);
      break;
    }
  }
}

void UdsServer::handle_writable(int fd) {
  auto it = clients_.find(fd);
  if (it == clients_.end()) return;
  auto& ob = it->second.outbuf;
  while (!ob.empty()) {
    ssize_t n = ::write(fd, ob.data(), ob.size());
    if (n > 0) {
      ob.erase(0, static_cast<size_t>(n));
    } else if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
      break;
    } else {
      close_client(fd);
      break;
    }
  }
}

void UdsServer::close_client(int fd) {
  auto it = clients_.find(fd);
  if (it != clients_.end()) {
    ::close(fd);
    clients_.erase(it);
  }
}

std::vector<LineMsg> UdsServer::poll_once(int timeout_ms) {
  std::vector<LineMsg> lines;
  // Build poll fds
  std::vector<struct pollfd> fds;
  if (listen_fd_ >= 0) fds.push_back(pollfd{listen_fd_, POLLIN, 0});
  for (auto& kv : clients_) {
    short ev = POLLIN;
    if (!kv.second.outbuf.empty()) ev |= POLLOUT;
    fds.push_back(pollfd{kv.first, ev, 0});
  }
  int rc = ::poll(fds.data(), static_cast<nfds_t>(fds.size()), timeout_ms);
  if (rc <= 0) return lines;
  // Iterate and handle
  size_t idx = 0;
  if (listen_fd_ >= 0) {
    if (fds[idx].revents & POLLIN) accept_new();
    idx++;
  }
  for (; idx < fds.size(); ++idx) {
    int fd = fds[idx].fd;
    if (fds[idx].revents & (POLLERR | POLLHUP | POLLNVAL)) { close_client(fd); continue; }
    if (fds[idx].revents & POLLIN) handle_readable(fd, lines);
    if (fds[idx].revents & POLLOUT) handle_writable(fd);
  }
  return lines;
}

void UdsServer::send_line(int fd, const std::string& line) {
  auto it = clients_.find(fd);
  if (it == clients_.end()) return;
  if (!line.empty() && line.back() == '\n') it->second.outbuf += line; else it->second.outbuf += line + "\n";
}

void UdsServer::broadcast_line(const std::string& line) {
  for (auto& kv : clients_) send_line(kv.first, line);
}

} // namespace ipc
