ifndef QCONFIG
QCONFIG=qconfig.mk
endif
include $(QCONFIG)

NAME=log_writer
# CXXFLAGS (not CCFLAGS) is what the make rules pass to the C++ compiler. gnu++17 is C++17 with the POSIX functions
# QNX declares (sleep, usleep, ...); -g puts file and line in the program so a crash can be traced to its source.
CXXFLAGS+=-std=gnu++17 -Wall -Wextra -g

LDFLAGS+=-lslog2

include $(MKFILES_ROOT)/qtargets.mk
