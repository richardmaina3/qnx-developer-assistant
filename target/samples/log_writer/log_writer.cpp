// log_writer: writes to the QNX system log (slogger2) so that a tool reading the log has something
// of its own to find. It registers a buffer set with slog2_register() and writes with slog2f().
//
//   log_writer [period_ms]   at start: one error, one warning and one info line; then an info line
//                            every period and a warning every third period, until it is stopped
//
// Its lines show in `slog2info -S` under the program name and process id. Output on stdout is
// not what the system log holds: a program started at boot has no terminal, so this is where
// QNX services report. The lines of a program that has ended are kept only for a short while.
#include <cstdint>
#include <cstdio>
#include <cstdlib>

#include <sys/slog2.h>
#include <unistd.h>

namespace {

constexpr int kDefaultPeriodMs = 1000;
constexpr int kMinPeriodMs = 100;
constexpr int kMaxPeriodMs = 60000;
constexpr int kBufferPages = 8;
constexpr int kEveryThird = 3;
constexpr unsigned kMicrosPerMilli = 1000;
// Event codes are the program's own: they show in the log next to the severity.
constexpr std::uint16_t kCodeStart = 1;
constexpr std::uint16_t kCodeTick = 2;

int parse_period(int argc, char **argv) {
    if (argc < 2) {
        return kDefaultPeriodMs;
    }
    const long value = std::strtol(argv[1], nullptr, 10);
    return (value >= kMinPeriodMs && value <= kMaxPeriodMs) ? static_cast<int>(value) : -1;
}

}  // namespace

int main(int argc, char **argv) {
    const int period_ms = parse_period(argc, argv);
    if (period_ms < 0) {
        std::fputs("usage: log_writer [period_ms]   (100 to 60000)\n", stderr);
        return 2;
    }

    slog2_buffer_set_config_t config{};
    config.num_buffers = 1;
    config.buffer_set_name = "log_writer";
    config.verbosity_level = SLOG2_INFO;
    config.buffer_config[0].buffer_name = "log_writer";
    config.buffer_config[0].num_pages = kBufferPages;
    slog2_buffer_t buffers[1] = {};
    if (slog2_register(&config, buffers, 0) != 0) {
        std::perror("slog2_register");
        return 1;
    }

    slog2f(buffers[0], kCodeStart, SLOG2_ERROR, "log_writer: seeded error, code %d", 42);
    slog2f(buffers[0], kCodeStart, SLOG2_WARNING, "log_writer: seeded warning");
    slog2f(buffers[0], kCodeStart, SLOG2_INFO, "log_writer: started, one line every %d ms", period_ms);
    std::setvbuf(stdout, nullptr, _IOLBF, 0);
    std::puts("log_writer: logging until stopped");

    for (int tick = 1;; ++tick) {
        usleep(static_cast<useconds_t>(period_ms) * kMicrosPerMilli);
        slog2f(buffers[0], kCodeTick, SLOG2_INFO, "log_writer: heartbeat %d", tick);
        if (tick % kEveryThird == 0) {
            slog2f(buffers[0], kCodeTick, SLOG2_WARNING, "log_writer: warning number %d", tick / kEveryThird);
        }
    }
}
