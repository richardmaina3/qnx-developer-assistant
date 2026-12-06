// log_writer: writes to the QNX system log (slogger2) so that a tool reading the log has something
// of its own to find. It registers a buffer set with slog2_register() and writes with slog2f().
//
//   log_writer [period_ms]   logs an error, a warning and an info line, then an info line every period
//                            and a warning every third, until it is stopped (default period 1000 ms)
//   log_writer ok            logs three info lines and exits 0
//   log_writer fail          logs why it cannot start (an error and a critical line) and exits 1,
//                            printing nothing: the only reason is in the system log
//   log_writer crash         logs one info line, prints a line, then dereferences a null pointer: the
//                            program is killed and the log has no line about it
//
// Its lines show in `slog2info -S` under the program name and process id. Output on stdout is
// not what the system log holds: a program started at boot has no terminal, so this is where
// QNX services report. The lines of a program that has ended are kept only for a short while.
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <string_view>

#include <sys/slog2.h>
#include <unistd.h>

namespace {

constexpr int kDefaultPeriodMs = 1000;
constexpr int kMinPeriodMs = 100;
constexpr int kMaxPeriodMs = 60000;
constexpr int kBufferPages = 8;
constexpr int kEveryThird = 3;
constexpr int kSamples = 128;
constexpr int kUsageExit = 2;
constexpr int kFailExit = 1;
constexpr unsigned kMicrosPerMilli = 1000;
// Event codes are the program's own: they show in the log next to the severity.
constexpr std::uint16_t kCodeStart = 1;
constexpr std::uint16_t kCodeTick = 2;
constexpr std::uint16_t kCodeConfig = 7;

slog2_buffer_t open_log() {
    slog2_buffer_set_config_t config{};
    config.num_buffers = 1;
    config.buffer_set_name = "log_writer";
    config.verbosity_level = SLOG2_INFO;
    config.buffer_config[0].buffer_name = "log_writer";
    config.buffer_config[0].num_pages = kBufferPages;
    slog2_buffer_t buffers[1] = {};
    if (slog2_register(&config, buffers, 0) != 0) {
        std::perror("slog2_register");
        std::exit(kFailExit);
    }
    return buffers[0];
}

int run_ok(slog2_buffer_t log) {
    slog2f(log, kCodeStart, SLOG2_INFO, "log_writer: started");
    slog2f(log, kCodeTick, SLOG2_INFO, "log_writer: read %d samples", kSamples);
    slog2f(log, kCodeTick, SLOG2_INFO, "log_writer: finished, no errors");
    std::printf("log_writer: processed %d samples\n", kSamples);
    return EXIT_SUCCESS;
}

int run_fail(slog2_buffer_t log) {
    slog2f(log, kCodeStart, SLOG2_INFO, "log_writer: started");
    slog2f(log, kCodeConfig, SLOG2_ERROR, "log_writer: cannot open /etc/log_writer.conf: errno %d (No such file or directory)", ENOENT);
    slog2f(log, kCodeConfig, SLOG2_CRITICAL, "log_writer: no configuration, giving up");
    return kFailExit;
}

int run_crash(slog2_buffer_t log) {
    slog2f(log, kCodeStart, SLOG2_INFO, "log_writer: started");
    std::setvbuf(stdout, nullptr, _IOLBF, 0);
    std::puts("log_writer: reading");
    volatile int *nothing = nullptr;
    *nothing = 1;
    return EXIT_SUCCESS;
}

[[noreturn]] void run_until_stopped(slog2_buffer_t log, int period_ms) {
    slog2f(log, kCodeStart, SLOG2_ERROR, "log_writer: seeded error, code %d", 42);
    slog2f(log, kCodeStart, SLOG2_WARNING, "log_writer: seeded warning");
    slog2f(log, kCodeStart, SLOG2_INFO, "log_writer: started, one line every %d ms", period_ms);
    std::setvbuf(stdout, nullptr, _IOLBF, 0);
    std::puts("log_writer: logging until stopped");
    for (int tick = 1;; ++tick) {
        usleep(static_cast<useconds_t>(period_ms) * kMicrosPerMilli);
        slog2f(log, kCodeTick, SLOG2_INFO, "log_writer: heartbeat %d", tick);
        if (tick % kEveryThird == 0) {
            slog2f(log, kCodeTick, SLOG2_WARNING, "log_writer: warning number %d", tick / kEveryThird);
        }
    }
}

int usage() {
    std::fputs("usage: log_writer [period_ms | ok | fail | crash]   (period 100 to 60000)\n", stderr);
    return kUsageExit;
}

}  // namespace

int main(int argc, char **argv) {
    const std::string_view mode = argc > 1 ? argv[1] : "";
    int period_ms = kDefaultPeriodMs;
    if (!mode.empty() && mode != "ok" && mode != "fail" && mode != "crash") {
        period_ms = static_cast<int>(std::strtol(argv[1], nullptr, 10));
        if (period_ms < kMinPeriodMs || period_ms > kMaxPeriodMs) {
            return usage();
        }
    }
    slog2_buffer_t log = open_log();
    if (mode == "ok") {
        return run_ok(log);
    }
    if (mode == "fail") {
        return run_fail(log);
    }
    if (mode == "crash") {
        return run_crash(log);
    }
    run_until_stopped(log, period_ms);
}
