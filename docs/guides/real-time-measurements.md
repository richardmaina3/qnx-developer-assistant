# Seeing what priority does: the `realtime` template

`qnx_new_project` with `template=realtime` writes a small program that measures how late a periodic thread wakes up, and
builds it for x86_64 and aarch64le. It shows the one thing a real-time system promises: the highest-priority thread that
is ready runs first.

```
<name> [priority 1-63] [period_ms 1-1000] [seconds 1-60] [load|noload]
```

- A thread asks the kernel for a timer pulse every `period_ms` (`timer_create` with `SIGEV_PULSE`) and waits for it with
  `MsgReceivePulse`. Each wake-up's lateness (when it ran, minus when it was due) is recorded.
- With `load` (the default) one busy thread per CPU runs at priority 5, below the shell and ssh so the target stays
  usable. A periodic thread above 5 preempts them; one at 5 or below waits for its share of the time slice.
- The program prints the median, the 99th percentile (p99), the maximum and the number of wake-ups more than a whole period
  late.

```
qnx_run binary=<name>/nto/x86_64/o/<name> args=[60]
qnx_run binary=<name>/nto/x86_64/o/<name> args=[5]
```

## What the numbers show on QEMU

Five runs at each priority on each target (`tests/fixtures/realtime-experiment.json` and
`realtime-experiment-aarch64.json`, recorded with `scripts/capture_fixture.py --realtime`; 500 wake-ups of 10 ms each,
against two busy threads):

| | priority 60 | priority 5 |
|---|---|---|
| p99 lateness, x86_64 | 2.4 to 3.3 ms | 9.2 to 10.3 ms |
| p99 lateness, aarch64le | 2.3 to 3.0 ms | 9.8 to 11.0 ms |
| missed wake-ups (a period or more late) | 0 in every run | 3 to 9 |

The higher priority had the shorter tail in every pair of runs, on both targets, and the tests check exactly that
(`tests/unit/test_realtime.py`). Only the ordering is claimed: the targets are emulated, the clock tick of 1 ms puts the
median at about 1 to 2.7 ms whatever the priority, and an occasional large maximum comes from the emulator, not from the
scheduler. Real timing needs real hardware.

## Two things that make the figures wrong

- **Inherited pulse priority.** With `SIGEV_PULSE_PRIO_INHERIT` the pulse was delivered at a priority that hid the effect
  completely (in an earlier version, against busy threads at 10, the same p99 at priority 10 and at 60). The template passes the thread's own priority explicitly.
- **A coarse timer on the host (Windows).** If a run with `noload` reports a median near 7.8 ms and a maximum near
  15.6 ms, the emulator's timer is ticking at Windows' default 15.6 ms. We saw this once on an aarch64 target: every
  program on it looked slow (`clock_nanosleep` showed the same), and it went back to normal when timer-resolution
  throttling was switched off for the QEMU process (PowerShell, Windows 11):

```powershell
Add-Type -TypeDefinition @'
using System; using System.Runtime.InteropServices;
public static class PT {
  [StructLayout(LayoutKind.Sequential)] public struct STATE { public uint Version; public uint ControlMask; public uint StateMask; }
  [DllImport("kernel32.dll")] public static extern IntPtr OpenProcess(uint access, bool inherit, int pid);
  [DllImport("kernel32.dll")] public static extern bool SetProcessInformation(IntPtr h, int cls, ref STATE s, int size);
}
'@
$h = [PT]::OpenProcess(0x0200, $false, (Get-Process qemu-system-aarch64).Id)   # PROCESS_SET_INFORMATION
$s = New-Object PT+STATE; $s.Version = 1; $s.ControlMask = 4; $s.StateMask = 0  # IGNORE_TIMER_RESOLUTION: controlled, off
[PT]::SetProcessInformation($h, 4, [ref]$s, 12)                                  # 4 = ProcessPowerThrottling
```

The cause is probably Windows 11's handling of background processes' timer requests; we did not establish it, and the
x86_64 target did not show it. Whatever the cause, check a `noload` run before trusting any figures.
