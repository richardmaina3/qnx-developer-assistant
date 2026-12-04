// message_server: a QNX native message-passing server.
//
// It registers the name "demo_server" and waits in MsgReceive until a client sends a message.
// It then replies "pong: <text>" with MsgReply and waits again. An optional argument is a delay
// in milliseconds before each reply: while the server waits, the client stays blocked until its
// reply arrives (the REPLY-blocked state that pidin shows).
//
//   message_server [reply_delay_ms]
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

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

constexpr unsigned kMicrosecondsPerMillisecond = 1000;

// Owns the name the clients look up; the name goes away when this object does.
class NameAttach {
public:
    explicit NameAttach(const char *name) : attach_(name_attach(nullptr, name, 0)) {}
    ~NameAttach() {
        if (attach_ != nullptr) {
            name_detach(attach_, 0);
        }
    }
    NameAttach(const NameAttach &) = delete;
    NameAttach &operator=(const NameAttach &) = delete;

    explicit operator bool() const { return attach_ != nullptr; }
    int channel() const { return attach_->chid; }

private:
    name_attach_t *attach_;
};

void reply_to(int rcvid, const demo::Ping &request, unsigned delay_ms) {
    std::printf("message_server: received \"%s\"\n", request.text);
    if (delay_ms > 0) {
        usleep(delay_ms * kMicrosecondsPerMillisecond);
    }
    demo::Pong reply{};
    std::snprintf(reply.text, sizeof reply.text, "pong: %s", request.text);
    MsgReply(rcvid, EOK, &reply, sizeof reply);
}

int serve(int channel, unsigned delay_ms) {
    for (;;) {
        demo::Ping request{};
        const int rcvid = MsgReceive(channel, &request, sizeof request, nullptr);
        if (rcvid < 0) {
            std::perror("message_server: MsgReceive");
            return EXIT_FAILURE;
        }
        if (rcvid == 0) {
            continue;  // a pulse, for example a client disconnecting
        }
        if (request.type == _IO_CONNECT) {
            MsgReply(rcvid, EOK, nullptr, 0);  // name_open() connects with this system message first
            continue;
        }
        if (request.type != demo::kPing) {
            MsgError(rcvid, ENOSYS);
            continue;
        }
        request.text[sizeof request.text - 1] = '\0';
        reply_to(rcvid, request, delay_ms);
    }
}

}  // namespace

int main(int argc, char **argv) {
    std::setvbuf(stdout, nullptr, _IOLBF, 0);
    const unsigned delay_ms = argc > 1 ? static_cast<unsigned>(std::strtoul(argv[1], nullptr, 10)) : 0;
    NameAttach name{demo::kServerName};
    if (!name) {
        std::perror("message_server: name_attach");
        return EXIT_FAILURE;
    }
    std::printf("message_server: ready as \"%s\"\n", demo::kServerName);
    return serve(name.channel(), delay_ms);
}
