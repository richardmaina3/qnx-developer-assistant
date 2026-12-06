ifndef QCONFIG
QCONFIG=qconfig.mk
endif
include $(QCONFIG)

NAME=log_writer
CCFLAGS+=-std=c++17 -Wall -Wextra

LDFLAGS+=-lslog2

include $(MKFILES_ROOT)/qtargets.mk
