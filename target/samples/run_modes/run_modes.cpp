// run_modes: one program whose behaviour is chosen on the command line, so a tool that runs
// programs on the target can be tried against every outcome.
//
//   run_modes ok           prints two lines and exits 0
//   run_modes fail         prints to stderr and exits 3
//   run_modes hang         prints a line, then waits until it is stopped (stdout is line-buffered)
//   run_modes silent_hang  the same, but stdout stays block-buffered, so its line is lost when the
//                          program is killed: the usual surprise of printf when stdout is a pipe
#include <cstdio>
#include <cstdlib>
#include <string_view>

#include <unistd.h>

namespace {

constexpr int kFailExit = 3;
constexpr int kUsageExit = 2;
constexpr unsigned kSleepSeconds = 3600;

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
    std::fputs("usage: run_modes ok|fail|hang|silent_hang\n", stderr);
    return kUsageExit;
}

}  // namespace

int main(int argc, char **argv) {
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
