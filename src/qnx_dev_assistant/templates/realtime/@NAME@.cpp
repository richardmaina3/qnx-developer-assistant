// @NAME@: what a thread's priority buys you on QNX, measured.
//
//   @NAME@ [priority] [period_ms] [seconds] [load|noload]
//
// A periodic thread asks the kernel for a timer pulse every period_ms and records how late each
// wake-up is. By default (load) one busy thread per CPU runs at priority 5 and competes for the
// processors; that is below the shell and ssh (priority 10), so the target stays usable meanwhile.
// QNX schedules by priority: a periodic thread above 5 preempts the busy threads at once, a
// periodic thread at 5 or below waits for a share of the time slice. Run it at a high priority and
// at 5 and compare p99 and the missed count.
// (In an emulator an occasional large max comes from the emulator, not from the scheduler.)
//
// The timer is the native one: timer_create() with SIGEV_PULSE delivers a pulse (a tiny message)
// to a channel, and MsgReceivePulse() blocks until it arrives. The pulse carries the priority
// given here, so the wake-up is scheduled at that priority too.
//
// Exit status 0 means it ran, 2 means the arguments were wrong, 1 means a QNX call failed
// (setting a real-time priority needs root).
#include <pthread.h>
#include <sched.h>
#include <time.h>
#include <unistd.h>

#include <sys/neutrino.h>
#include <sys/siginfo.h>

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <thread>
#include <utility>
#include <vector>

namespace {

constexpr int kMinPriority = 1;
constexpr int kMaxPriority = 63;
constexpr int kLoadPriority = 5;
constexpr int kDefaultPriority = kLoadPriority;
constexpr long kDefaultPeriodMs = 10;
constexpr long kMaxPeriodMs = 1000;
constexpr long kDefaultSeconds = 5;
constexpr long kMaxSeconds = 60;
constexpr long long kNanosecondsPerMillisecond = 1000000;
constexpr long long kNanosecondsPerSecond = 1000000000;
constexpr long long kNanosecondsPerMicrosecond = 1000;
constexpr int kPulseCode = _PULSE_CODE_MINAVAIL;
constexpr int kUsageExit = 2;

struct Options {
    int priority = kDefaultPriority;
    long period_ms = kDefaultPeriodMs;
    long seconds = kDefaultSeconds;
    bool load = true;
};

int usage() {
    std::fputs("usage: @NAME@ [priority 1-63] [period_ms 1-1000] [seconds 1-60] [load|noload]\n", stderr);
    return kUsageExit;
}

// A whole number in [low, high]; anything else (empty, trailing text, out of range) is refused.
bool parse_number(const char *text, long low, long high, long &value) {
    char *end = nullptr;
    errno = 0;
    const long parsed = std::strtol(text, &end, 10);
    if (errno != 0 || end == text || *end != '\0' || parsed < low || parsed > high) {
        return false;
    }
    value = parsed;
    return true;
}

bool parse_options(int argc, char **argv, Options &options) {
    long value = 0;
    int next = 1;
    if (next < argc && parse_number(argv[next], kMinPriority, kMaxPriority, value)) {
        options.priority = static_cast<int>(value);
        ++next;
    } else if (next < argc && std::strcmp(argv[next], "load") != 0 && std::strcmp(argv[next], "noload") != 0) {
        return false;
    }
    if (next < argc && parse_number(argv[next], 1, kMaxPeriodMs, value)) {
        options.period_ms = value;
        ++next;
    }
    if (next < argc && parse_number(argv[next], 1, kMaxSeconds, value)) {
        options.seconds = value;
        ++next;
    }
    if (next < argc) {
        if (std::strcmp(argv[next], "noload") == 0) {
            options.load = false;
        } else if (std::strcmp(argv[next], "load") != 0) {
            return false;
        }
        ++next;
    }
    return next == argc;
}

bool set_priority(int priority) {
    sched_param param{};
    param.sched_priority = priority;
    return pthread_setschedparam(pthread_self(), SCHED_RR, &param) == EOK;
}

long long to_ns(const timespec &time) {
    return time.tv_sec * kNanosecondsPerSecond + time.tv_nsec;
}

long long now_ns() {
    timespec now{};
    clock_gettime(CLOCK_MONOTONIC, &now);
    return to_ns(now);
}

// One busy thread per CPU, all at priority 5, until this object goes away.
class Load {
public:
    explicit Load(unsigned threads) {
        for (unsigned i = 0; i < threads; ++i) {
            workers_.emplace_back([this] { spin(); });
        }
    }
    ~Load() {
        stop_ = true;
        for (auto &worker : workers_) {
            worker.join();
        }
    }
    Load(const Load &) = delete;
    Load &operator=(const Load &) = delete;

private:
    void spin() {
        set_priority(kLoadPriority);
        unsigned long counter = 0;
        while (!stop_) {
            counter = counter + 1;
        }
    }

    std::atomic<bool> stop_{false};
    std::vector<std::thread> workers_;
};

// A channel to receive on and a timer whose expiry sends a pulse to it, at the given priority.
class PulseTimer {
public:
    explicit PulseTimer(int priority) {
        channel_ = ChannelCreate(0);
        if (channel_ < 0) {
            return;
        }
        connection_ = ConnectAttach(0, 0, channel_, _NTO_SIDE_CHANNEL, 0);
        if (connection_ < 0) {
            return;
        }
        sigevent event{};
        SIGEV_PULSE_INIT(&event, connection_, priority, kPulseCode, 0);
        ready_ = timer_create(CLOCK_MONOTONIC, &event, &timer_) == 0;
    }
    ~PulseTimer() {
        if (ready_) {
            timer_delete(timer_);
        }
        if (connection_ >= 0) {
            ConnectDetach(connection_);
        }
        if (channel_ >= 0) {
            ChannelDestroy(channel_);
        }
    }
    PulseTimer(const PulseTimer &) = delete;
    PulseTimer &operator=(const PulseTimer &) = delete;

    explicit operator bool() const { return ready_; }

    // Fire once, at an absolute time on CLOCK_MONOTONIC. Arming the next time after each pulse keeps
    // the schedule exact: a repeating timer rounds its interval to the clock tick and drifts.
    void arm(long long when_ns) const {
        itimerspec spec{};
        spec.it_value.tv_sec = when_ns / kNanosecondsPerSecond;
        spec.it_value.tv_nsec = when_ns % kNanosecondsPerSecond;
        timer_settime(timer_, TIMER_ABSTIME, &spec, nullptr);
    }

    bool wait() const {
        _pulse pulse{};
        return MsgReceivePulse(channel_, &pulse, sizeof pulse, nullptr) == 0;
    }

private:
    int channel_ = -1;
    int connection_ = -1;
    timer_t timer_{};
    bool ready_ = false;
};

struct Lateness {
    long long median_us;
    long long p99_us;
    long long max_us;
    std::size_t missed;
};

// Lateness is how long after its due time each wake-up happened. A wake-up that is more than one
// whole period late has missed its slot.
Lateness summarize(std::vector<long long> late_ns, long long period_ns) {
    const std::size_t missed = static_cast<std::size_t>(
        std::count_if(late_ns.begin(), late_ns.end(), [period_ns](long long late) { return late >= period_ns; }));
    std::sort(late_ns.begin(), late_ns.end());
    const auto at = [&late_ns](double quantile) {
        return late_ns[static_cast<std::size_t>(quantile * static_cast<double>(late_ns.size() - 1))] / kNanosecondsPerMicrosecond;
    };
    return Lateness{at(0.5), at(0.99), at(1.0), missed};
}

int measure(const Options &options) {
    const unsigned cpus = static_cast<unsigned>(std::max(1L, sysconf(_SC_NPROCESSORS_ONLN)));
    const long long period_ns = options.period_ms * kNanosecondsPerMillisecond;
    const std::size_t wakeups = static_cast<std::size_t>(options.seconds * 1000 / options.period_ms);

    if (options.load) {
        std::printf("@NAME@: periodic thread at priority %d, every %ld ms for %ld s, against %u busy threads at priority %d\n",
                    options.priority, options.period_ms, options.seconds, cpus, kLoadPriority);
    } else {
        std::printf("@NAME@: periodic thread at priority %d, every %ld ms for %ld s, with no busy threads\n",
                    options.priority, options.period_ms, options.seconds);
    }
    std::fflush(stdout);

    if (!set_priority(options.priority)) {
        std::fprintf(stderr, "@NAME@: cannot set priority %d: %s (setting a real-time priority needs root)\n",
                     options.priority, std::strerror(errno));
        return EXIT_FAILURE;
    }
    const PulseTimer timer{options.priority};
    if (!timer) {
        std::perror("@NAME@: timer_create");
        return EXIT_FAILURE;
    }
    std::vector<long long> late_ns;
    late_ns.reserve(wakeups);
    {
        std::unique_ptr<Load> load;
        if (options.load) {
            load = std::make_unique<Load>(cpus);
        }
        const long long first = now_ns() + period_ns;
        timer.arm(first);
        for (std::size_t i = 0; i < wakeups; ++i) {
            if (!timer.wait()) {
                std::perror("@NAME@: MsgReceivePulse");
                return EXIT_FAILURE;
            }
            const long long due = first + static_cast<long long>(i) * period_ns;
            late_ns.push_back(now_ns() - due);
            timer.arm(due + period_ns);
        }
    }
    const Lateness result = summarize(std::move(late_ns), period_ns);
    std::printf("@NAME@: %zu wake-ups, lateness in microseconds: median %lld, p99 %lld, max %lld, missed %zu\n",
                wakeups, result.median_us, result.p99_us, result.max_us, result.missed);
    return EXIT_SUCCESS;
}

}  // namespace

int main(int argc, char **argv) {
    Options options;
    if (!parse_options(argc, argv, options)) {
        return usage();
    }
    return measure(options);
}
