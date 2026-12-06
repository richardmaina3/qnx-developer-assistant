// @NAME@: a first program for QNX 8.0.
//
//   @NAME@ [who]    prints a greeting, then the process id and the operating system it runs on
//
// Build it for the QEMU target (x86_64) and the ARM target (aarch64le) with the recursive make
// in this folder, copy the x86_64 program to the target and run it. Exit status 0 means it
// worked, 2 means the arguments were wrong. Start your own program from here: edit this file.
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include <sys/utsname.h>
#include <unistd.h>

namespace {

constexpr const char *kDefaultWho = "QNX";
constexpr int kUsageExit = 2;

int usage() {
    std::fputs("usage: @NAME@ [who]\n", stderr);
    return kUsageExit;
}

}  // namespace

int main(int argc, char **argv) {
    if (argc > 2 || (argc == 2 && std::strcmp(argv[1], "-h") == 0)) {
        return usage();
    }
    const char *who = argc == 2 ? argv[1] : kDefaultWho;
    utsname system{};
    uname(&system);
    std::printf("@NAME@: hello, %s\n", who);
    std::printf("@NAME@: process %d on %s %s (%s)\n", static_cast<int>(getpid()), system.sysname, system.release, system.machine);
    return EXIT_SUCCESS;
}
