// run_modes: one program whose behaviour is chosen on the command line, so a tool that runs
// programs on the target can be tried against every outcome.
//
//   run_modes ok           prints two lines and exits 0
//   run_modes fail         prints to stderr and exits 3
//   run_modes hang         prints a line, then waits until it is stopped (stdout is line-buffered)
//   run_modes silent_hang  the same, but stdout stays block-buffered, so its line is lost when the
//                          program is killed: the usual surprise of printf when stdout is a pipe
//   run_modes signal N     raises signal N (1 to 31) in itself: when the signal ends the program, the
//                          exit status the shell reports is 128 + N
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <string_view>

#include <unistd.h>

namespace {

constexpr int kFailExit = 3;
constexpr int kUsageExit = 2;
constexpr unsigned kSleepSeconds = 3600;
constexpr int kLastSignal = 31;

int run_ok() {
    std::puts("run_modes: ok");
    std::puts("run_modes: finished normally");
    return EXIT_SUCCESS;
}

int run_fail() {
    std::fputs("run_modes: failing on purpose\n", stderr);
    return kFailExit;
}

[[noreturn]] void wait_to_be_stopped(bool line_buffered) {
    if (line_buffered) {
        std::setvbuf(stdout, nullptr, _IOLBF, 0);
    }
    std::puts("run_modes: waiting to be stopped");
    for (;;) {
        sleep(kSleepSeconds);
    }
}

int usage() {
    std::fputs("usage: run_modes ok|fail|hang|silent_hang|signal N\n", stderr);
    return kUsageExit;
}

// Raise signal N (a number from 1 to 31) in this process. Whatever the signal does by default
// (usually: end the program) happens to it, the same as when the system sends it.
int raise_signal(std::string_view text) {
    const int number = std::atoi(std::string(text).c_str());
    if (number < 1 || number > kLastSignal) {
        return usage();
    }
    std::printf("run_modes: raising signal %d\n", number);
    std::fflush(stdout);
    std::raise(number);
    std::puts("run_modes: still running after the signal");
    return EXIT_SUCCESS;
}

}  // namespace

int main(int argc, char **argv) {
    if (argc == 3 && std::string_view{argv[1]} == "signal") {
        return raise_signal(argv[2]);
    }
    if (argc != 2) {
        return usage();
    }
    const std::string_view mode{argv[1]};
    if (mode == "ok") {
        return run_ok();
    }
    if (mode == "fail") {
        return run_fail();
    }
    if (mode == "hang") {
        wait_to_be_stopped(true);
    }
    if (mode == "silent_hang") {
        wait_to_be_stopped(false);
    }
    return usage();
}
