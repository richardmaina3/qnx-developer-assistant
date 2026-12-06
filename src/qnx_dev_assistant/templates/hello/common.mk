ifndef QCONFIG
QCONFIG=qconfig.mk
endif
include $(QCONFIG)

NAME=@NAME@
CCFLAGS+=-std=c++17 -Wall -Wextra

include $(MKFILES_ROOT)/qtargets.mk
