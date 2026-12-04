ifndef QCONFIG
QCONFIG=qconfig.mk
endif
include $(QCONFIG)

NAME=message_server
CCFLAGS+=-std=c++17 -Wall -Wextra

include $(MKFILES_ROOT)/qtargets.mk
