/* NeoOS kernel linker script (milestone 8.6).
   Two PT_LOAD segments so the kernel no longer links as one RWX blob
   (ld warned about that) and so the UEFI loader copies text and data
   separately. __bss_start/__bss_end let boot.S zero .bss itself instead of
   trusting whatever the loader or firmware left in RAM. */
ENTRY(_start)

PHDRS {
    text PT_LOAD FLAGS(5);  /* R-X */
    data PT_LOAD FLAGS(6);  /* RW  */
}

SECTIONS {
    . = 0x40000000;

    .text.boot : {
        *(.text.boot)
    } :text

    .text : {
        . = ALIGN(0x800);       /* VBAR_EL1 requires a 2KB-aligned table */
        *(.text.vectors)
        *(.text)
        *(.text.*)
    } :text

    .rodata : {
        *(.rodata)
        *(.rodata.*)
    } :text

    . = ALIGN(4096);

    .data : {
        *(.data)
        *(.data.*)
    } :data

    .bss : {
        __bss_start = .;
        *(.bss)
        *(.bss.*)
        *(COMMON)
        . = . + 0x8000;         /* kernel stack */
        . = ALIGN(16);
        _stack_top = .;
        __bss_end = .;
    } :data

    _kernel_end = .;
}
