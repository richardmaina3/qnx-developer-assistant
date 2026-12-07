# Running an aarch64 target (optional)

By default the tools use one QEMU target running QNX 8.0 on x86_64. You can add a second one running QNX 8.0 on
aarch64 (`aarch64le`). With both set up:

- `qnx_run` reads the program's architecture from its ELF header and sends it to the matching target. You never name a host.
- `qnx_processes` and `qnx_logs` look at the target of your last `qnx_run` (x86_64 before any run), or at the one you
  name with `arch`, and say which one answered.
- `qnx_doctor` checks the second target as its own part (`target_aarch64`).
- `qnx_new_project` also names each project's aarch64 binary.

With no second target nothing changes, and `qnx_run` refuses an aarch64 program with the x86_64 path to use instead.

Tested on a Windows 11 host with QEMU 11.1.0, an SDP 8.0.0 install and a QNX 8.0.0 aarch64 image. The aarch64 target is
emulated, so it boots in about a minute and runs more slowly than the x86_64 one; ssh answers in about the same time.
Linux and macOS hosts have not been tried.

## What you need

Two packages from QNX Software Center, on top of the SDP:

| Package | Why |
|---|---|
| `com.qnx.qnx800.target.qemuvirt` (QEMU virt board support) | provides `startup-qemu-virt`; without it `mkqnximage` stops with `Host file 'startup-qemu-virt' not available` |
| `com.qnx.qnx800.target.driver.virtio.devb` (virtio block driver) | provides `devb-virtio`; without it the image warns `Host file 'sbin/devb-virtio' missing` and boots with no disk, so there is no ssh |

and `qemu-system-aarch64` (it comes with QEMU).

## Build the image

In a new folder for the target, with the SDP environment set up (on Windows `mkqnximage-wrapper.bat` does that):

```
mkqnximage-wrapper.bat --noprompt --hostname=<name> --type=qemu --arch=aarch64le --aarch64-version=8.2 --ssh-ident=<path to your public key> --build
```

- Give the key path with forward slashes (`C:/Users/you/.ssh/key.pub`): `mkqnximage` drops backslashes.
- `--aarch64-version=8.2` selects the `virt-7.2` machine and a Cortex-A76 CPU. The default preset asks for `virt-4.2`,
  which recent QEMU versions no longer have (`qemu-system-aarch64 -machine help` lists what yours has).
- `--ssh-ident` installs your key, as for the x86_64 target. Use the key your ssh alias points at.

## Start it

`mkqnximage --run` adds a network device after the random-number device, but the image expects its virtual devices in the
order disk, network, random-number device. In the wrong order the target boots but has no network and sshd has no random
seed. So start QEMU yourself from the target's folder, with the devices in that order and ssh forwarded to port 2223:

```
qemu-system-aarch64 -machine virt-7.2 -cpu cortex-a76 -smp 2 -m 1G ^
  -drive file=output/disk-qemu.vmdk,if=none,id=drv0 -device virtio-blk-device,drive=drv0 ^
  -netdev user,id=net0,hostfwd=tcp::2223-:22,hostfwd=tcp::8001-:8000 -device virtio-net-device,netdev=net0,mac=<the OPT_MACADDR in local/options> ^
  -pidfile output/qemu.pid -nographic -kernel output/ifs.bin -serial file:output/qemu.out ^
  -object rng-builtin,id=rng0 -device virtio-rng-device,rng=rng0
```

(`^` continues a line in the Windows command prompt; use `\` in a Linux shell.) Run it in the background. The console goes
to `output/qemu.out`; after about a minute it ends with `Startup complete` and a line naming `aarch64le`.

## Add the ssh alias

A copy of your x86_64 block with the other port and a different name:

```
Host qnx-qemu-aarch64
    HostName 127.0.0.1
    Port 2223
    User root
    MACs hmac-sha2-256
    IdentityFile <path to your key>
    IdentitiesOnly yes
```

Check it with `ssh qnx-qemu-aarch64 "uname -a"`; the line ends with `aarch64le`.

## Tell the tools

Set `QNX_TARGET_ALIAS_AARCH64` to that alias in your MCP client's server entry, next to `QNX_TARGET_ALIAS` (see the
README's configuration section), and restart the server. It must differ from `QNX_TARGET_ALIAS`. Then run `qnx_doctor`:
it should pass `target_aarch64` and report the target as `QNX 8.0.0 aarch64le`. If the alias points at the x86_64 target
by mistake, the doctor says the alias is not an aarch64le target.

## Stop it

Like the x86_64 target: `ssh <alias> "shutdown -b"`, wait until it stops answering, then end the QEMU process
(its id is in `output/qemu.pid`). Ending QEMU first can corrupt the target's data partition.
