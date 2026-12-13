# NeoOS kernel (AArch64, QEMU virt). Milestone 8.6.
#
# Toolchain: aarch64-linux-gnu-gcc + ld (Debian/Ubuntu package
# gcc-aarch64-linux-gnu), and qemu-system-aarch64 for running.
#
# -ffreestanding -nostdlib : no libc, the kernel is the whole program
# -fno-builtin            : kernel.c defines memcpy/memset/memmove/memcmp
# -fno-pie -fno-common    : the image is linked at a fixed physical address
# -fno-stack-protector    : no TLS/guard runtime exists
# -mgeneral-regs-only     : no FP/SIMD register use (see boot.S: FPEN is on
#                           anyway, but the kernel avoids FP entirely)
# -mstrict-align          : with the MMU off every access is Device-nGnRnE,
#                           which faults on unaligned access. Without this
#                           GCC merges "struct window" field stores into
#                           unaligned 8-byte stores and the GUI dies with a
#                           data abort (DFSC 0x21) on the first redraw.
# -Wall -Wextra           : the 8.6 build is warning-free with both
CFLAGS  ?= -ffreestanding -nostdlib -fno-builtin -fno-pie -fno-common \
           -fno-stack-protector -fno-asynchronous-unwind-tables \
           -mgeneral-regs-only -mstrict-align -Wall -Wextra -O2
LDFLAGS ?= -T linker.ld -z max-page-size=4096
# Plain '=' on purpose: make predefines CC=cc, so '?=' would never apply.
# Command-line overrides (make CC=clang ...) still win.
CC = aarch64-linux-gnu-gcc
LD = aarch64-linux-gnu-ld

OBJS = boot.o kernel.o vectors.o

all: kernel.elf

%.o: %.S
	$(CC) $(CFLAGS) -c $< -o $@

%.o: %.c
	$(CC) $(CFLAGS) -c $< -o $@

kernel.elf: $(OBJS) linker.ld
	$(LD) $(LDFLAGS) -o $@ $(OBJS)

# Serial shell only (no display devices): every shell command is reachable.
run: kernel.elf
	qemu-system-aarch64 -machine virt -cpu cortex-a57 -m 128 -nographic \
	  -nic none -kernel kernel.elf

# GUI: ramfb display, virtio tablet/keyboard; UART stays on the terminal.
run-gui: kernel.elf
	qemu-system-aarch64 -machine virt -cpu cortex-a57 -m 128 \
	  -device ramfb -device virtio-tablet-device -device virtio-keyboard-device \
	  -display vnc=:99 -serial mon:stdio -kernel kernel.elf

# NEOFS disk: virtio-blk-device is the mmio transport (virtio-blk-pci
# would be PCI, which this kernel does not scan).
disk.img:
	qemu-img create -f raw disk.img 16M

run-disk: kernel.elf disk.img
	qemu-system-aarch64 -machine virt -cpu cortex-a57 -m 128 -nographic \
	  -nic none -drive if=none,id=hd,file=disk.img,format=raw \
	  -device virtio-blk-device,drive=hd -kernel kernel.elf

clean:
	rm -f $(OBJS) kernel.elf

.PHONY: all run run-gui run-disk clean
