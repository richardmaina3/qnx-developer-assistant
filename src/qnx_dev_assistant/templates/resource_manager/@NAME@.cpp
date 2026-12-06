// @NAME@: a QNX resource manager. It owns the path /dev/@NAME@, so any program (or a shell) can
// use the device with plain open, read and write: the microkernel turns each of those calls
// into a message to this process, and the handlers below answer them.
//
//   @NAME@           registers /dev/@NAME@ and serves it until it is stopped (needs root)
//
// Try it from a second shell on the target:
//   cat /dev/@NAME@                   prints the text the device holds
//   echo new text > /dev/@NAME@       replaces it
// A real driver keeps hardware state where this file keeps a short string.
#include <algorithm>
#include <array>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>

// <sys/iofunc.h> must come before <sys/dispatch.h>: it tells the handlers' signatures that the
// per-open data is an iofunc_ocb_t.
#include <sys/iofunc.h>
#include <sys/dispatch.h>
#include <sys/stat.h>

namespace {

constexpr const char *kPath = "/dev/@NAME@";
constexpr const char *kFirstText = "hello from @NAME@\n";
constexpr std::size_t kCapacity = 128;
constexpr mode_t kMode = S_IFNAM | 0666;  // a named special file that anyone may read and write
constexpr int kMaxMessage = 2048;

// What the device holds. The attributes (owner, mode, size) are the ones QNX keeps for the path.
struct Device {
    std::array<char, kCapacity> text{};
    std::size_t size = 0;
    iofunc_attr_t attr{};
};

Device device;

// A read of /dev/@NAME@: hand back the text from the caller's current offset.
int on_read(resmgr_context_t *ctp, io_read_t *msg, iofunc_ocb_t *ocb) {
    if (const int status = iofunc_read_verify(ctp, msg, ocb, nullptr); status != EOK) {
        return status;
    }
    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE) {
        return ENOSYS;
    }
    const std::size_t offset = static_cast<std::size_t>(ocb->offset);
    const std::size_t left = device.size > offset ? device.size - offset : 0;
    const std::size_t count = std::min<std::size_t>(left, msg->i.nbytes);
    _IO_SET_READ_NBYTES(ctp, count);
    if (count == 0) {
        return _RESMGR_NPARTS(0);  // end of the text
    }
    SETIOV(ctp->iov, device.text.data() + offset, count);
    ocb->offset += static_cast<off_t>(count);
    ocb->attr->flags |= IOFUNC_ATTR_ATIME;
    return _RESMGR_NPARTS(1);
}

// A write to /dev/@NAME@: replace the text with what the caller sent (up to the capacity).
int on_write(resmgr_context_t *ctp, io_write_t *msg, iofunc_ocb_t *ocb) {
    if (const int status = iofunc_write_verify(ctp, msg, ocb, nullptr); status != EOK) {
        return status;
    }
    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE) {
        return ENOSYS;
    }
    const std::size_t count = std::min<std::size_t>(msg->i.nbytes, kCapacity);
    if (resmgr_msgread(ctp, device.text.data(), count, sizeof msg->i) == -1) {
        return errno;
    }
    device.size = count;
    device.attr.nbytes = static_cast<off_t>(count);
    ocb->attr->flags |= IOFUNC_ATTR_MTIME | IOFUNC_ATTR_CTIME;
    _IO_SET_WRITE_NBYTES(ctp, msg->i.nbytes);
    return _RESMGR_NPARTS(0);
}

}  // namespace

int main() {
    std::setvbuf(stdout, nullptr, _IOLBF, 0);
    dispatch_t *dispatch = dispatch_create();
    if (dispatch == nullptr) {
        std::perror("@NAME@: dispatch_create");
        return EXIT_FAILURE;
    }

    resmgr_attr_t resmgr_attr{};
    resmgr_attr.nparts_max = 1;
    resmgr_attr.msg_max_size = kMaxMessage;
    resmgr_connect_funcs_t connect_funcs;
    resmgr_io_funcs_t io_funcs;
    iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &connect_funcs, _RESMGR_IO_NFUNCS, &io_funcs);
    io_funcs.read = on_read;
    io_funcs.write = on_write;

    iofunc_attr_init(&device.attr, kMode, nullptr, nullptr);
    device.size = std::min<std::size_t>(std::strlen(kFirstText), kCapacity);
    std::memcpy(device.text.data(), kFirstText, device.size);
    device.attr.nbytes = static_cast<off_t>(device.size);

    if (resmgr_attach(dispatch, &resmgr_attr, kPath, _FTYPE_ANY, 0, &connect_funcs, &io_funcs, &device.attr) == -1) {
        std::perror("@NAME@: resmgr_attach (are you root?)");
        return EXIT_FAILURE;
    }
    dispatch_context_t *context = dispatch_context_alloc(dispatch);
    if (context == nullptr) {
        std::perror("@NAME@: dispatch_context_alloc");
        return EXIT_FAILURE;
    }
    std::printf("@NAME@: serving %s\n", kPath);
    for (;;) {
        if (dispatch_block(context) == nullptr) {
            std::perror("@NAME@: dispatch_block");
            return EXIT_FAILURE;
        }
        dispatch_handler(context);
    }
}
