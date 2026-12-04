// message_client: sends one message to message_server with MsgSend and prints the reply.
//
//   message_client [text]
//
// The client looks the server up by name with name_open(). If the server is not running yet it
// tries again for a few seconds, so the two programs can be started in either order.
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include <sys/dispatch.h>
#include <sys/iomsg.h>
#include <sys/neutrino.h>
#include <unistd.h>

// The messages message_server and message_client exchange. Both samples carry this
// block; keep the two copies the same.
namespace demo {

constexpr const char *kServerName = "demo_server";
constexpr std::uint16_t kPing = _IO_MAX + 1;  // message types above _IO_MAX belong to the application

struct Ping {
    std::uint16_t type;
    char text[48];
};

struct Pong {
    char text[64];
};

}  // namespace demo

namespace {

constexpr int kAttempts = 30;
constexpr unsigned kPauseMicroseconds = 100000;
constexpr int kNoServerExit = 1;
constexpr int kSendFailedExit = 2;

// Owns the connection to the server and closes it when the object goes away.
class NameOpen {
public:
    explicit NameOpen(const char *name) {
        for (int attempt = 0; attempt < kAttempts && coid_ == -1; ++attempt) {
            coid_ = name_open(name, 0);
            if (coid_ == -1) {
                usleep(kPauseMicroseconds);
            }
        }
    }
    ~NameOpen() {
        if (coid_ != -1) {
            name_close(coid_);
        }
    }
    NameOpen(const NameOpen &) = delete;
    NameOpen &operator=(const NameOpen &) = delete;

    explicit operator bool() const { return coid_ != -1; }
    int connection() const { return coid_; }

private:
    int coid_ = -1;
};

}  // namespace

int main(int argc, char **argv) {
    std::setvbuf(stdout, nullptr, _IOLBF, 0);
    NameOpen server{demo::kServerName};
    if (!server) {
        std::fprintf(stderr, "message_client: no server named \"%s\" (start message_server first)\n", demo::kServerName);
        return kNoServerExit;
    }
    demo::Ping request{};
    request.type = demo::kPing;
    std::snprintf(request.text, sizeof request.text, "%s", argc > 1 ? argv[1] : "hello");
    demo::Pong reply{};
    if (MsgSend(server.connection(), &request, sizeof request, &reply, sizeof reply) == -1) {
        std::perror("message_client: MsgSend");
        return kSendFailedExit;
    }
    reply.text[sizeof reply.text - 1] = '\0';
    std::printf("message_client: reply \"%s\"\n", reply.text);
    return EXIT_SUCCESS;
}
