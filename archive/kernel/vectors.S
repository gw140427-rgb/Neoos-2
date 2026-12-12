// NeoOS exception vectors.
//   IRQ          -> irq_dispatch (C), which may return a different stack to
//                   switch tasks.
//   Sync/SError  -> report ESR/ELR/FAR. A synchronous fault is fatal unless
//                   the fault handler asks to resume (it does that only for a
//                   physical-address probe that must tolerate unmapped memory).
//
// Both entries save the full integer register frame before calling C: the
// handler is ordinary C code and is free to clobber x0-x18, so a resume path
// must put every register back exactly as the interrupted code left it.
// (Overwriting registers here used to be invisible because sync faults only
// ended in a halt; resuming showed it immediately.)
.section .text.vectors
.global vectors
.balign 0x800
vectors:
    // Current EL with SP0
    .balign 0x80
    b sync_entry
    .balign 0x80
    b irq_entry
    .balign 0x80
    b hang_vec
    .balign 0x80
    b hang_vec
    // Current EL with SPx (where the kernel runs)
    .balign 0x80
    b sync_entry
    .balign 0x80
    b irq_entry
    .balign 0x80
    b hang_vec
    .balign 0x80
    b serror_entry
    // Lower EL AArch64
    .balign 0x80
    b hang_vec
    .balign 0x80
    b hang_vec
    .balign 0x80
    b hang_vec
    .balign 0x80
    b hang_vec
    // Lower EL AArch32
    .balign 0x80
    b hang_vec
    .balign 0x80
    b hang_vec
    .balign 0x80
    b hang_vec
    .balign 0x80
    b hang_vec

.macro SAVE_REGS
    sub sp, sp, #272
    stp x0, x1, [sp, #0]
    stp x2, x3, [sp, #16]
    stp x4, x5, [sp, #32]
    stp x6, x7, [sp, #48]
    stp x8, x9, [sp, #64]
    stp x10, x11, [sp, #80]
    stp x12, x13, [sp, #96]
    stp x14, x15, [sp, #112]
    stp x16, x17, [sp, #128]
    stp x18, x19, [sp, #144]
    stp x20, x21, [sp, #160]
    stp x22, x23, [sp, #176]
    stp x24, x25, [sp, #192]
    stp x26, x27, [sp, #208]
    stp x28, x29, [sp, #224]
    str x30, [sp, #240]
    mrs x0, elr_el1
    str x0, [sp, #248]
    mrs x0, spsr_el1
    str x0, [sp, #256]
.endm

.macro RESTORE_REGS
    ldr x30, [sp, #240]
    ldp x28, x29, [sp, #224]
    ldp x26, x27, [sp, #208]
    ldp x24, x25, [sp, #192]
    ldp x22, x23, [sp, #176]
    ldp x20, x21, [sp, #160]
    ldp x18, x19, [sp, #144]
    ldp x16, x17, [sp, #128]
    ldp x14, x15, [sp, #112]
    ldp x12, x13, [sp, #96]
    ldp x10, x11, [sp, #80]
    ldp x8, x9, [sp, #64]
    ldp x6, x7, [sp, #48]
    ldp x4, x5, [sp, #32]
    ldp x2, x3, [sp, #16]
    ldp x0, x1, [sp, #0]
    add sp, sp, #272
.endm

sync_entry:
    SAVE_REGS
    bl sync_exception_report
    cbz x0, hang_sync
    // The handler fixed up elr_el1; only the integer registers need restoring.
    RESTORE_REGS
    eret
hang_sync:
    b hang_sync

serror_entry:
    SAVE_REGS
    bl serror_report
hang_serror:
    b hang_serror

hang_vec:
    b hang_vec

irq_entry:
    SAVE_REGS
    mov x0, sp
    bl irq_dispatch
    mov sp, x0
    ldr x0, [sp, #248]
    msr elr_el1, x0
    ldr x0, [sp, #256]
    msr spsr_el1, x0
    RESTORE_REGS
    eret
