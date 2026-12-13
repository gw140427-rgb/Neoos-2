// NeoOS kernel - milestone 8.6 (C audit + serial shell fix) on top of
// milestones 1-7 (boot, serial shell, ramfb, timer IRQ, page allocator,
// preemptive multitasking, RAM filesystem) and milestone 8.x (virtio-input
// window manager, virtio-gpu display). QEMU virt platform, AArch64.
//
// 8.6 changes (see README):
//   - RAM size measured by probing instead of the old hard-coded 128MB
//     ceiling (bigger machines wasted memory, smaller ones got pages past
//     the end of RAM), with the page bitmap sized for up to 1GB.
//   - The serial console is usable again: CRLF line endings, TX FIFO flow
//     control, line editing (backspace/Ctrl-C/Ctrl-U), ANSI clear, and no
//     background task spamming the UART.
//   - New shell commands: ver/uname, echo, info, uptime, tasks, tick,
//     reboot/halt (PSCI), besides help/ls/write/cat/rm/mem/clear.
//   - Exception reporting decodes ESR_EL1 and reports SErrors instead of
//     hanging silently.
//   - The GUI no longer dies on its first redraw: with the MMU off all
//     accesses are Device-nGnRnE (unaligned access faults), and GCC had
//     merged struct field stores into unaligned 8-byte stores. The kernel is
//     now built with -mstrict-align and boot.S clears SCTLR_EL1.A.

#define NEOOS_VERSION "8.6"
#define NEOOS_ARCH "aarch64"

volatile unsigned int *const UART0 = (unsigned int *)0x09000000;

/* ---------- freestanding memory helpers ----------
   There is no libc (-nostdlib) and no compiler-rt, so the kernel provides
   the handful of routines GCC may still emit calls for. -fno-builtin (see
   Makefile) keeps the compiler from turning these definitions into calls to
   themselves. */
void *memcpy(void *dst, const void *src, unsigned long n) {
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    while (n--) *d++ = *s++;
    return dst;
}
void *memset(void *dst, int c, unsigned long n) {
    unsigned char *d = (unsigned char *)dst;
    while (n--) *d++ = (unsigned char)c;
    return dst;
}
void *memmove(void *dst, const void *src, unsigned long n) {
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    if (d < s) {
        while (n--) *d++ = *s++;
    } else {
        d += n; s += n;
        while (n--) *--d = *--s;
    }
    return dst;
}
int memcmp(const void *a, const void *b, unsigned long n) {
    const unsigned char *x = (const unsigned char *)a, *y = (const unsigned char *)b;
    while (n--) {
        if (*x != *y) return (int)*x - (int)*y;
        x++; y++;
    }
    return 0;
}

/* ---------- serial (PL011 UART, the QEMU "COM1") ---------- */
#define UART_DR 0
#define UART_FR 6
#define UART_FR_RXFE (1u << 4)  /* receive FIFO empty */
#define UART_FR_TXFF (1u << 5)  /* transmit FIFO full */
#define UART_FR_ERR  (0xFu << 8) /* OE | BE | PE | FE */

static void uart_putc_raw(char c) {
    while (UART0[UART_FR] & UART_FR_TXFF) { /* wait for room in the TX FIFO */ }
    UART0[UART_DR] = (unsigned int)(unsigned char)c;
}
// Serial consoles need a carriage return before every line feed; a bare LF
// only moves the cursor down (the "staircase" output the old shell had).
static void uart_putc(char c) {
    if (c == '\n') uart_putc_raw('\r');
    uart_putc_raw(c);
}
static void uart_puts(const char *s) {
    while (*s) uart_putc(*s++);
}
// Non-blocking read: -1 when no byte is waiting (or the byte was garbled and
// discarded), otherwise the received byte.
static int uart_trygetc(void) {
    unsigned int fr = UART0[UART_FR];
    if (fr & UART_FR_ERR) { (void)UART0[UART_DR]; return -1; }
    if (fr & UART_FR_RXFE) return -1;
    return (int)(UART0[UART_DR] & 0xFF);
}
static char uart_getc(void) {
    for (;;) {
        int c = uart_trygetc();
        if (c >= 0) return (char)c;
    }
}
static void uart_putnum(unsigned long v) {
    char buf[24];
    int i = 0;
    if (v == 0) { uart_putc('0'); return; }
    while (v) { buf[i++] = (char)('0' + (v % 10)); v /= 10; }
    while (i) uart_putc(buf[--i]);
}
static void uart_puthex(unsigned long v) {
    const char *h = "0123456789abcdef";
    uart_puts("0x");
    for (int i = 60; i >= 0; i -= 4) uart_putc(h[(v >> i) & 0xF]);
}

/* ---------- milestone 4: GIC + generic timer interrupts ---------- */
static volatile unsigned int *const GICD = (volatile unsigned int *)0x08000000;
static volatile unsigned int *const GICC = (volatile unsigned int *)0x08010000;
static volatile unsigned char *const GICD_PRIO = (volatile unsigned char *)0x08000400;
#define INTID_TIMER 30

/* Timer tick every 100ms: the scheduler switches tasks on a tick, so a 1s
   tick meant the shell could sit idle for a whole second waiting for input.
   10Hz keeps the interactive latency low; the GUI clock and 'uptime' still
   work in seconds (ticks / TICK_HZ). */
#define TICK_HZ 10
static volatile unsigned long ticks = 0;
static unsigned long cntfrq = 0;
static unsigned long switches = 0;   /* scheduler context switches */
static int tick_print = 0;           /* 'tick on' makes the timer chatty */

static inline unsigned long read_cntfrq(void) {
    unsigned long v; __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(v)); return v;
}
static inline void write_cntp_tval(unsigned long v) {
    __asm__ volatile("msr cntp_tval_el0, %0" :: "r"(v));
}
static inline void write_cntp_ctl(unsigned long v) {
    __asm__ volatile("msr cntp_ctl_el0, %0" :: "r"(v));
}

static void irq_init(void) {
    extern char vectors[];
    __asm__ volatile("msr vbar_el1, %0" :: "r"(vectors));
    GICD[0] = 1;                          // distributor on
    GICD_PRIO[INTID_TIMER] = 0x00;        // highest priority
    GICD[0x100 / 4] |= (1u << INTID_TIMER); // enable INTID 30
    GICC[0] = 1;                          // CPU interface on
    GICC[1] = 0xFF;                       // priority mask: allow all
    cntfrq = read_cntfrq();
    write_cntp_tval(cntfrq / TICK_HZ);    // first tick in 100ms
    write_cntp_ctl(1);                    // timer on, IRQ unmasked
    __asm__ volatile("msr daifclr, #2");  // unmask IRQ at the CPU
}

static unsigned long uptime_seconds(void) { return ticks / TICK_HZ; }

/* ---------- milestone 6: preemptive multitasking (2 tasks, switch on tick) ---------- */
struct task {
    unsigned long saved_sp;
};
static struct task tasks[2];
static int current_task = 0;
static int sched_ready = 0;
static unsigned char task_b_stack[16384] __attribute__((aligned(16)));

/* The idle/demo task used to print "B: n" forever, which buried the serial
   shell under a flood of text. It now just counts in the background; the
   'tasks' command shows the counter (and the switch count) so the
   preemptive scheduler is still observable. */
static volatile unsigned long task_b_count = 0;
static void task_b(void) {
    for (;;) {
        task_b_count++;
        for (volatile unsigned long i = 0; i < 20000000UL; i++) {
        }
    }
}

static void sched_init(void) {
    unsigned long top = (unsigned long)task_b_stack + sizeof(task_b_stack);
    unsigned long *frame = (unsigned long *)(top - 272);
    for (int i = 0; i < 34; i++) frame[i] = 0;
    frame[248 / 8] = (unsigned long)task_b; // ELR: start at task_b
    frame[256 / 8] = 0x5;                   // SPSR: EL1h, exceptions unmasked
    tasks[1].saved_sp = (unsigned long)frame;
    sched_ready = 1;
    uart_puts("sched on\n");
}

unsigned long irq_dispatch(unsigned long sp) {
    unsigned int iar = GICC[3];           // IAR (0x0C)
    unsigned int id = iar & 0x3FF;
    if (id == INTID_TIMER) {
        ticks++;
        if (tick_print) {
            uart_puts("tick ");
            uart_putnum(ticks);
            uart_putc('\n');
        }
        write_cntp_tval(cntfrq / TICK_HZ); // rearm for the next tick
        GICC[4] = iar;                    // EOIR (0x10)
        if (sched_ready) {
            tasks[current_task].saved_sp = sp;
            current_task = (current_task + 1) % 2;
            switches++;
            return tasks[current_task].saved_sp;
        }
        return sp;
    }
    GICC[4] = iar;                        // EOIR (0x10)
    return sp;
}

#define RAM_BASE    0x40000000UL
#define RAM_CEILING (RAM_BASE + 1024UL * 1024 * 1024)  /* documented maximum */
#define PROBE_STEP  0x200000UL                          /* 2MB */
#define PROBE_MARK  0x4E4F534D454D4F53UL                /* "SOMESON" */

/* Set while a physical-address probe (see the RAM sizing code below) is
   running; the synchronous fault handler uses these to resume instead of
   halting when a probe touches an address that is not backed by RAM. */
static volatile int abort_probe = 0;
static volatile int abort_seen = 0;
/* Same idea for the PSCI conduit probe (see psci_call): set while an SMC
   is being tried, so the handler can resume past it when SMC is UNDEF
   (no EL3 firmware) instead of halting. */
static volatile int psci_smc_probe = 0;
static volatile int psci_smc_undef = 0;

/* ---------- exception reporting ----------
   A synchronous exception used to print two registers and stop. Decoding
   ESR_EL1 plus FAR_EL1/SPSR_EL1 is the difference between "it hangs" and
   knowing which kind of fault (and at which address) happened. */
static const char *ec_name(unsigned long ec) {
    switch (ec) {
        case 0x00: return "unknown reason";
        case 0x01: return "trapped WFI or WFE";
        case 0x07: return "SVE/SIMD/FP access trapped";
        case 0x0E: return "illegal execution state";
        case 0x15: return "SVC from same EL";
        case 0x16: return "HVC from same EL";
        case 0x17: return "SMC from same EL";
        case 0x18: return "trapped MSR/MRS/system instruction";
        case 0x20: return "instruction abort from lower EL";
        case 0x21: return "instruction abort from same EL";
        case 0x22: return "PC alignment fault";
        case 0x24: return "data abort from lower EL";
        case 0x25: return "data abort from same EL";
        case 0x26: return "SP alignment fault";
        case 0x2C: return "trapped floating-point exception";
        case 0x3C: return "BRK (breakpoint)";
    }
    return "unhandled exception class";
}
static void exception_dump(const char *kind, unsigned long esr, unsigned long elr) {
    unsigned long far, spsr;
    __asm__ volatile("mrs %0, far_el1" : "=r"(far));
    __asm__ volatile("mrs %0, spsr_el1" : "=r"(spsr));
    uart_puts("\n*** ");
    uart_puts(kind);
    uart_puts(" esr=");
    uart_puthex(esr);
    uart_puts(" (") ;
    uart_puts(ec_name((esr >> 26) & 0x3F));
    uart_puts(")\n    iss=");
    uart_puthex(esr & 0x1FFFFFFUL);
    uart_puts(" elr=");
    uart_puthex(elr);
    uart_puts(" far=");
    uart_puthex(far);
    uart_puts(" spsr=");
    uart_puthex(spsr);
    uart_puts("\n    kernel halted\n");
}
/* Called from the vector table with the interrupted state live. Returns 1
   when the caller should resume (elr_el1 has been advanced past the faulting
   instruction), 0 when the kernel has to stop here. Only a RAM probe may
   resume: for every other fault, halting and reporting is the honest answer. */
int sync_exception_report(void) {
    unsigned long esr, elr;
    __asm__ volatile("mrs %0, esr_el1" : "=r"(esr));
    __asm__ volatile("mrs %0, elr_el1" : "=r"(elr));
    unsigned long ec = (esr >> 26) & 0x3F;
    unsigned long far;
    __asm__ volatile("mrs %0, far_el1" : "=r"(far));
    int probe_fault = abort_probe && far >= RAM_BASE &&
                      (ec == 0x24 || ec == 0x25 || ec == 0x20 || ec == 0x21);
    if (probe_fault) {
        abort_seen = 1;
        __asm__ volatile("msr elr_el1, %0" :: "r"(elr + 4));
        return 1;
    }
    /* SMC with no EL3 behind it is UNDEF (EC 0x00) taken at EL1, which
       is recoverable; that is what makes trying SMC before HVC safe. */
    if (psci_smc_probe && ec == 0x00) {
        psci_smc_undef = 1;
        __asm__ volatile("msr elr_el1, %0" :: "r"(elr + 4));
        return 1;
    }
    exception_dump("SYNC EXCEPTION", esr, elr);
    return 0;
}
void serror_report(void) {
    unsigned long esr, elr;
    __asm__ volatile("mrs %0, esr_el1" : "=r"(esr));
    __asm__ volatile("mrs %0, elr_el1" : "=r"(elr));
    exception_dump("SYSTEM ERROR (SError)", esr, elr);
}

/* ---------- fw_cfg (find and write the ramfb config) ---------- */
static volatile unsigned char *const FW_DATA = (volatile unsigned char *)0x09020000;
static volatile unsigned short *const FW_SEL = (volatile unsigned short *)0x09020008;

static unsigned short bswap16(unsigned short v) { return (unsigned short)((v >> 8) | (v << 8)); }
static void fw_select(unsigned short sel) { *FW_SEL = bswap16(sel); }
static unsigned char fw_read8(void) { return *FW_DATA; }
static unsigned int fw_read32be(void) {
    unsigned int v = 0;
    for (int i = 0; i < 4; i++) v = (v << 8) | fw_read8();
    return v;
}
static unsigned short fw_read16be(void) {
    return (unsigned short)((fw_read8() << 8) | fw_read8());
}
static int name_eq(const char *a, const char *b) {
    while (*a && *b && *a == *b) { a++; b++; }
    return *a == *b;
}

// Returns the fw_cfg selector of the named file, or -1.
static int fw_find_file(const char *want) {
    fw_select(0x0019); // FW_CFG_FILE_DIR
    unsigned int count = fw_read32be();
    for (unsigned int i = 0; i < count; i++) {
        unsigned int size = fw_read32be(); (void)size;
        unsigned short sel = fw_read16be();
        fw_read16be(); // reserved
        char name[56];
        for (int j = 0; j < 56; j++) name[j] = (char)fw_read8();
        name[55] = 0;
        if (name_eq(name, want)) return (int)sel;
    }
    return -1;
}

/* ---------- framebuffer ---------- */
#define FB_W 1024
#define FB_H 768
static unsigned int fb[FB_W * FB_H];

/* fw_cfg DMA write: modern QEMU ignores data-port writes, so the ramfb
   config must go through the DMA interface at fw_cfg base + 0x10. */
static unsigned int bswap32(unsigned int v) {
    return ((v & 0xFF) << 24) | ((v & 0xFF00) << 8) | ((v >> 8) & 0xFF00) | ((v >> 24) & 0xFF);
}
static unsigned long long bswap64(unsigned long long v) {
    return ((unsigned long long)bswap32((unsigned int)v) << 32) | bswap32((unsigned int)(v >> 32));
}
struct fw_dma {
    unsigned int control;       // big-endian on the wire
    unsigned int length;        // big-endian
    unsigned long long address; // big-endian
};
static volatile struct fw_dma dma __attribute__((aligned(16)));
static volatile unsigned long long *const FW_DMA = (volatile unsigned long long *)0x09020010;

static void fw_dma_write(int sel, const void *buf, unsigned int len) {
    dma.control = bswap32(((unsigned int)sel << 16) | (1u << 3) | (1u << 4)); // SELECT | WRITE
    dma.length = bswap32(len);
    dma.address = bswap64((unsigned long long)(unsigned long)buf);
    __asm__ volatile("dmb sy" ::: "memory");
    *FW_DMA = bswap64((unsigned long long)(unsigned long)&dma);
    while (bswap32(dma.control) != 0) {
    }
}

static int fb_ready = 0;
static void disp_flush(void); /* defined in the virtio-gpu section below */
static void screen_init(void) {
    int sel = fw_find_file("etc/ramfb");
    if (sel < 0) {
        uart_puts("ramfb not found\n");
        return;
    }
    // Build the config: every field big-endian on the wire (write MSB first).
    unsigned long long addr = (unsigned long long)(unsigned long)fb;
    static unsigned char cfg[28];
    for (int i = 0; i < 8; i++) cfg[i] = (unsigned char)(addr >> (56 - 8 * i));
    unsigned int fields[5] = {0x34325258 /* XR24 = XRGB8888 */, 0, FB_W, FB_H, FB_W * 4};
    for (int f = 0; f < 5; f++)
        for (int i = 0; i < 4; i++)
            cfg[8 + f * 4 + i] = (unsigned char)(fields[f] >> (24 - 8 * i));
    fw_dma_write(sel, cfg, 28);
    fb_ready = 1;
    uart_puts("screen on\n");
}

static void draw_pixel(int x, int y, unsigned int color) {
    if (x >= 0 && x < FB_W && y >= 0 && y < FB_H) fb[y * FB_W + x] = color;
}
static void fill_rect(int x, int y, int w, int h, unsigned int color) {
    int x0 = x < 0 ? 0 : x, y0 = y < 0 ? 0 : y;
    int x1 = x + w > FB_W ? FB_W : x + w, y1 = y + h > FB_H ? FB_H : y + h;
    for (int j = y0; j < y1; j++) {
        unsigned int *row = &fb[j * FB_W];
        for (int i = x0; i < x1; i++) row[i] = color;
    }
}

/* Tiny 5x7 font: only the letters needed for "NeoOS" */
static const unsigned char glyph_N[7] = {0x11, 0x19, 0x15, 0x13, 0x11, 0x11, 0x11};
static const unsigned char glyph_e[7] = {0x00, 0x00, 0x0E, 0x11, 0x1F, 0x10, 0x0E};
static const unsigned char glyph_o[7] = {0x00, 0x00, 0x0E, 0x11, 0x11, 0x11, 0x0E};
static const unsigned char glyph_S[7] = {0x0F, 0x10, 0x10, 0x0E, 0x01, 0x01, 0x1E};

static void draw_letter(const unsigned char g[7], int x, int y, int scale, unsigned int color) {
    for (int row = 0; row < 7; row++)
        for (int col = 0; col < 5; col++)
            if (g[row] & (0x10 >> col))
                fill_rect(x + col * scale, y + row * scale, scale, scale, color);
}

static void draw_scene(void) {
    fill_rect(0, 0, FB_W, FB_H, 0x00101828);          // dark blue background
    fill_rect(312, 284, 400, 200, 0x00203040);        // panel
    int x = 352, y = 356, s = 10;
    draw_letter(glyph_N, x, y, s, 0x00FFFFFF); x += 60;
    draw_letter(glyph_e, x, y, s, 0x00FFFFFF); x += 60;
    draw_letter(glyph_o, x, y, s, 0x00FFFFFF); x += 60;
    draw_letter(glyph_o, x, y, s, 0x00FFFFFF); x += 60;
    draw_letter(glyph_S, x, y, s, 0x00FFFFFF);
    disp_flush();
}

/* ---------- milestone 8: full 8x8 font + text drawing ----------
   Glyphs: public-domain IBM VGA 8x8 font (font8x8_basic, chars 32..126).
   One byte per row, bit j (1<<j) is the pixel at column j. */
static const unsigned char font8x8[95][8] = {
    {0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00},
    {0x18, 0x3C, 0x3C, 0x18, 0x18, 0x00, 0x18, 0x00},
    {0x36, 0x36, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00},
    {0x36, 0x36, 0x7F, 0x36, 0x7F, 0x36, 0x36, 0x00},
    {0x0C, 0x3E, 0x03, 0x1E, 0x30, 0x1F, 0x0C, 0x00},
    {0x00, 0x63, 0x33, 0x18, 0x0C, 0x66, 0x63, 0x00},
    {0x1C, 0x36, 0x1C, 0x6E, 0x3B, 0x33, 0x6E, 0x00},
    {0x06, 0x06, 0x03, 0x00, 0x00, 0x00, 0x00, 0x00},
    {0x18, 0x0C, 0x06, 0x06, 0x06, 0x0C, 0x18, 0x00},
    {0x06, 0x0C, 0x18, 0x18, 0x18, 0x0C, 0x06, 0x00},
    {0x00, 0x66, 0x3C, 0xFF, 0x3C, 0x66, 0x00, 0x00},
    {0x00, 0x0C, 0x0C, 0x3F, 0x0C, 0x0C, 0x00, 0x00},
    {0x00, 0x00, 0x00, 0x00, 0x00, 0x0C, 0x0C, 0x06},
    {0x00, 0x00, 0x00, 0x3F, 0x00, 0x00, 0x00, 0x00},
    {0x00, 0x00, 0x00, 0x00, 0x00, 0x0C, 0x0C, 0x00},
    {0x60, 0x30, 0x18, 0x0C, 0x06, 0x03, 0x01, 0x00},
    {0x3E, 0x63, 0x73, 0x7B, 0x6F, 0x67, 0x3E, 0x00},
    {0x0C, 0x0E, 0x0C, 0x0C, 0x0C, 0x0C, 0x3F, 0x00},
    {0x1E, 0x33, 0x30, 0x1C, 0x06, 0x33, 0x3F, 0x00},
    {0x1E, 0x33, 0x30, 0x1C, 0x30, 0x33, 0x1E, 0x00},
    {0x38, 0x3C, 0x36, 0x33, 0x7F, 0x30, 0x78, 0x00},
    {0x3F, 0x03, 0x1F, 0x30, 0x30, 0x33, 0x1E, 0x00},
    {0x1C, 0x06, 0x03, 0x1F, 0x33, 0x33, 0x1E, 0x00},
    {0x3F, 0x33, 0x30, 0x18, 0x0C, 0x0C, 0x0C, 0x00},
    {0x1E, 0x33, 0x33, 0x1E, 0x33, 0x33, 0x1E, 0x00},
    {0x1E, 0x33, 0x33, 0x3E, 0x30, 0x18, 0x0E, 0x00},
    {0x00, 0x0C, 0x0C, 0x00, 0x00, 0x0C, 0x0C, 0x00},
    {0x00, 0x0C, 0x0C, 0x00, 0x00, 0x0C, 0x0C, 0x06},
    {0x18, 0x0C, 0x06, 0x03, 0x06, 0x0C, 0x18, 0x00},
    {0x00, 0x00, 0x3F, 0x00, 0x00, 0x3F, 0x00, 0x00},
    {0x06, 0x0C, 0x18, 0x30, 0x18, 0x0C, 0x06, 0x00},
    {0x1E, 0x33, 0x30, 0x18, 0x0C, 0x00, 0x0C, 0x00},
    {0x3E, 0x63, 0x7B, 0x7B, 0x7B, 0x03, 0x1E, 0x00},
    {0x0C, 0x1E, 0x33, 0x33, 0x3F, 0x33, 0x33, 0x00},
    {0x3F, 0x66, 0x66, 0x3E, 0x66, 0x66, 0x3F, 0x00},
    {0x3C, 0x66, 0x03, 0x03, 0x03, 0x66, 0x3C, 0x00},
    {0x1F, 0x36, 0x66, 0x66, 0x66, 0x36, 0x1F, 0x00},
    {0x7F, 0x46, 0x16, 0x1E, 0x16, 0x46, 0x7F, 0x00},
    {0x7F, 0x46, 0x16, 0x1E, 0x16, 0x06, 0x0F, 0x00},
    {0x3C, 0x66, 0x03, 0x03, 0x73, 0x66, 0x7C, 0x00},
    {0x33, 0x33, 0x33, 0x3F, 0x33, 0x33, 0x33, 0x00},
    {0x1E, 0x0C, 0x0C, 0x0C, 0x0C, 0x0C, 0x1E, 0x00},
    {0x78, 0x30, 0x30, 0x30, 0x33, 0x33, 0x1E, 0x00},
    {0x67, 0x66, 0x36, 0x1E, 0x36, 0x66, 0x67, 0x00},
    {0x0F, 0x06, 0x06, 0x06, 0x46, 0x66, 0x7F, 0x00},
    {0x63, 0x77, 0x7F, 0x7F, 0x6B, 0x63, 0x63, 0x00},
    {0x63, 0x67, 0x6F, 0x7B, 0x73, 0x63, 0x63, 0x00},
    {0x1C, 0x36, 0x63, 0x63, 0x63, 0x36, 0x1C, 0x00},
    {0x3F, 0x66, 0x66, 0x3E, 0x06, 0x06, 0x0F, 0x00},
    {0x1E, 0x33, 0x33, 0x33, 0x3B, 0x1E, 0x38, 0x00},
    {0x3F, 0x66, 0x66, 0x3E, 0x36, 0x66, 0x67, 0x00},
    {0x1E, 0x33, 0x07, 0x0E, 0x38, 0x33, 0x1E, 0x00},
    {0x3F, 0x2D, 0x0C, 0x0C, 0x0C, 0x0C, 0x1E, 0x00},
    {0x33, 0x33, 0x33, 0x33, 0x33, 0x33, 0x3F, 0x00},
    {0x33, 0x33, 0x33, 0x33, 0x33, 0x1E, 0x0C, 0x00},
    {0x63, 0x63, 0x63, 0x6B, 0x7F, 0x77, 0x63, 0x00},
    {0x63, 0x63, 0x36, 0x1C, 0x1C, 0x36, 0x63, 0x00},
    {0x33, 0x33, 0x33, 0x1E, 0x0C, 0x0C, 0x1E, 0x00},
    {0x7F, 0x63, 0x31, 0x18, 0x4C, 0x66, 0x7F, 0x00},
    {0x1E, 0x06, 0x06, 0x06, 0x06, 0x06, 0x1E, 0x00},
    {0x03, 0x06, 0x0C, 0x18, 0x30, 0x60, 0x40, 0x00},
    {0x1E, 0x18, 0x18, 0x18, 0x18, 0x18, 0x1E, 0x00},
    {0x08, 0x1C, 0x36, 0x63, 0x00, 0x00, 0x00, 0x00},
    {0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xFF},
    {0x0C, 0x0C, 0x18, 0x00, 0x00, 0x00, 0x00, 0x00},
    {0x00, 0x00, 0x1E, 0x30, 0x3E, 0x33, 0x6E, 0x00},
    {0x07, 0x06, 0x06, 0x3E, 0x66, 0x66, 0x3B, 0x00},
    {0x00, 0x00, 0x1E, 0x33, 0x03, 0x33, 0x1E, 0x00},
    {0x38, 0x30, 0x30, 0x3E, 0x33, 0x33, 0x6E, 0x00},
    {0x00, 0x00, 0x1E, 0x33, 0x3F, 0x03, 0x1E, 0x00},
    {0x1C, 0x36, 0x06, 0x0F, 0x06, 0x06, 0x0F, 0x00},
    {0x00, 0x00, 0x6E, 0x33, 0x33, 0x3E, 0x30, 0x1F},
    {0x07, 0x06, 0x36, 0x6E, 0x66, 0x66, 0x67, 0x00},
    {0x0C, 0x00, 0x0E, 0x0C, 0x0C, 0x0C, 0x1E, 0x00},
    {0x30, 0x00, 0x30, 0x30, 0x30, 0x33, 0x33, 0x1E},
    {0x07, 0x06, 0x66, 0x36, 0x1E, 0x36, 0x67, 0x00},
    {0x0E, 0x0C, 0x0C, 0x0C, 0x0C, 0x0C, 0x1E, 0x00},
    {0x00, 0x00, 0x33, 0x7F, 0x7F, 0x6B, 0x63, 0x00},
    {0x00, 0x00, 0x1F, 0x33, 0x33, 0x33, 0x33, 0x00},
    {0x00, 0x00, 0x1E, 0x33, 0x33, 0x33, 0x1E, 0x00},
    {0x00, 0x00, 0x3B, 0x66, 0x66, 0x3E, 0x06, 0x0F},
    {0x00, 0x00, 0x6E, 0x33, 0x33, 0x3E, 0x30, 0x78},
    {0x00, 0x00, 0x3B, 0x6E, 0x66, 0x06, 0x0F, 0x00},
    {0x00, 0x00, 0x3E, 0x03, 0x1E, 0x30, 0x1F, 0x00},
    {0x08, 0x0C, 0x3E, 0x0C, 0x0C, 0x2C, 0x18, 0x00},
    {0x00, 0x00, 0x33, 0x33, 0x33, 0x33, 0x6E, 0x00},
    {0x00, 0x00, 0x33, 0x33, 0x33, 0x1E, 0x0C, 0x00},
    {0x00, 0x00, 0x63, 0x6B, 0x7F, 0x7F, 0x36, 0x00},
    {0x00, 0x00, 0x63, 0x36, 0x1C, 0x36, 0x63, 0x00},
    {0x00, 0x00, 0x33, 0x33, 0x33, 0x3E, 0x30, 0x1F},
    {0x00, 0x00, 0x3F, 0x19, 0x0C, 0x26, 0x3F, 0x00},
    {0x38, 0x0C, 0x0C, 0x07, 0x0C, 0x0C, 0x38, 0x00},
    {0x18, 0x18, 0x18, 0x00, 0x18, 0x18, 0x18, 0x00},
    {0x07, 0x0C, 0x0C, 0x38, 0x0C, 0x0C, 0x07, 0x00},
    {0x6E, 0x3B, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00},
};

static void draw_char(int x, int y, char c, int scale, unsigned int color) {
    unsigned char uc = (unsigned char)c;
    if (uc < 32 || uc > 126) uc = '?';
    const unsigned char *g = font8x8[uc - 32];
    for (int row = 0; row < 8; row++)
        for (int col = 0; col < 8; col++)
            if (g[row] & (1u << col))
                fill_rect(x + col * scale, y + row * scale, scale, scale, color);
}
static void draw_text(int x, int y, const char *s, int scale, unsigned int color) {
    while (*s) { draw_char(x, y, *s++, scale, color); x += 8 * scale; }
}
static int text_w(const char *s, int scale) {
    int n = 0;
    while (s[n]) n++;
    return n * 8 * scale;
}
static char *u2s(unsigned long v, char *buf) {
    char tmp[24];
    int i = 0, j = 0;
    if (v == 0) tmp[i++] = '0';
    while (v) { tmp[i++] = (char)('0' + (v % 10)); v /= 10; }
    while (i) buf[j++] = tmp[--i];
    buf[j] = 0;
    return buf;
}
static void clock_str(unsigned long t, char *buf) { /* uptime as HH:MM:SS */
    unsigned long h = (t / 3600) % 100, m = (t / 60) % 60, s = t % 60;
    buf[0] = (char)('0' + h / 10); buf[1] = (char)('0' + h % 10); buf[2] = ':';
    buf[3] = (char)('0' + m / 10); buf[4] = (char)('0' + m % 10); buf[5] = ':';
    buf[6] = (char)('0' + s / 10); buf[7] = (char)('0' + s % 10); buf[8] = 0;
}

/* ---------- RAM size, measured instead of assumed ----------
   QEMU's ELF -kernel boot does not hand over a device tree (x0 is 0), so the
   only reliable size information is the machine itself: RAM starts at
   0x40000000 on virt, so walk up in 2MB steps writing a marker and reading
   it back. An address that is not backed by RAM raises a data abort; the
   synchronous handler turns that into a recoverable fault (see
   sync_exception_report) so the probe can continue instead of halting.
   The old code hard-coded the end of RAM at 0x48000000, which both wasted
   memory on bigger machines and, on a machine with less RAM, handed out
   pages whose first access was a fatal data abort. */
static int ram_present(unsigned long addr) {
    unsigned long v = 0;
    abort_seen = 0;
    abort_probe = 1;
    __asm__ volatile("dmb sy" ::: "memory");
    *(volatile unsigned long *)addr = PROBE_MARK;
    v = *(volatile unsigned long *)addr;
    __asm__ volatile("dmb sy" ::: "memory");
    abort_probe = 0;
    return !abort_seen && v == PROBE_MARK;
}
// Highest address (2MB aligned) that is still backed by RAM, or 0 when no
// probe succeeded (0 is never a valid answer: RAM starts at 0x40000000).
static unsigned long ram_end_probe(unsigned long from) {
    unsigned long a = (from + PROBE_STEP - 1) & ~(PROBE_STEP - 1);
    unsigned long last = 0;
    for (; a < RAM_CEILING; a += PROBE_STEP) {
        if (!ram_present(a)) break;
        last = a;
    }
    return last;
}
/* ---------- milestone 5: physical page allocator (4KB pages, bitmap) ---------- */
extern char _kernel_end[];
#define PAGE_SIZE 4096UL
/* The bitmap is a fixed array, so the allocator can never manage more than
   this; mem_pages is clamped to it (1GB covers the documented target). */
#define MAX_MEM_PAGES (1024UL * 1024 * 1024 / PAGE_SIZE)
static unsigned char page_bitmap[MAX_MEM_PAGES / 8];
static unsigned long mem_base = 0;
static unsigned long mem_end = 0;
static unsigned long mem_pages = 0;
static unsigned long mem_free = 0;

static void mem_init(void) {
    mem_base = ((unsigned long)_kernel_end + PAGE_SIZE - 1) & ~(PAGE_SIZE - 1);
    if (mem_base < RAM_BASE) mem_base = RAM_BASE;
    unsigned long last_ok = ram_end_probe(mem_base);
    if (!last_ok) {
        /* Nothing above the kernel answered: treat RAM as ending here
           rather than handing out memory we could not verify. */
        mem_end = mem_base;
        uart_puts("mem: RAM probe found nothing above the kernel\n");
    } else {
        /* RAM ends inside (last_ok, last_ok + 2MB]. Taking last_ok + 2MB
           would round UP past the real end whenever RAM is not a whole
           multiple of 2MB, handing out pages whose first access aborts.
           Refine at page granularity instead: mem_end is the first page
           that did not answer, so every page below it is known backed. */
        mem_end = last_ok + PAGE_SIZE;
        while (mem_end < last_ok + PROBE_STEP && mem_end < RAM_CEILING &&
               ram_present(mem_end))
            mem_end += PAGE_SIZE;
    }
    if (mem_end > RAM_CEILING) mem_end = RAM_CEILING;
    mem_pages = (mem_end > mem_base) ? (mem_end - mem_base) / PAGE_SIZE : 0;
    if (mem_pages > MAX_MEM_PAGES) mem_pages = MAX_MEM_PAGES;   /* bitmap limit */
    mem_free = mem_pages;
    memset(page_bitmap, 0, sizeof(page_bitmap));
    uart_puts("mem: ");
    uart_putnum(mem_pages * PAGE_SIZE / (1024 * 1024));
    uart_puts(" MB managed of ");
    uart_putnum((mem_end - RAM_BASE) / (1024 * 1024));
    uart_puts(" MB RAM (probed), ");
    uart_putnum(mem_free);
    uart_puts(" pages free up to ");
    uart_puthex(mem_end);
    uart_puts("\n");
}

static void *page_alloc(void) {
    for (unsigned long i = 0; i < mem_pages; i++) {
        if (!(page_bitmap[i / 8] & (1u << (i % 8)))) {
            page_bitmap[i / 8] |= (unsigned char)(1u << (i % 8));
            mem_free--;
            void *addr = (void *)(mem_base + i * PAGE_SIZE);
            memset(addr, 0, PAGE_SIZE);
            return addr;
        }
    }
    return 0;
}

static void page_free(void *ptr) {
    unsigned long addr = (unsigned long)ptr;
    if (addr < mem_base || addr >= mem_end) return;   /* not one of ours */
    unsigned long i = (addr - mem_base) / PAGE_SIZE;
    if (i >= mem_pages) return;
    if (page_bitmap[i / 8] & (1u << (i % 8))) {
        page_bitmap[i / 8] &= (unsigned char)~(1u << (i % 8));
        mem_free++;
    }
}

static void mem_selftest(void) {
    unsigned long free_before = mem_free;
    void *a = page_alloc();
    void *b = page_alloc();
    void *c = page_alloc();
    uart_puts("alloc a=");
    uart_puthex((unsigned long)a);
    uart_puts(" b=");
    uart_puthex((unsigned long)b);
    uart_puts(" c=");
    uart_puthex((unsigned long)c);
    uart_putc('\n');
    if (!a || !b || !c) { uart_puts("mem test FAIL: out of pages\n"); return; }
    unsigned int *w = (unsigned int *)a;
    w[0] = 0xDEADBEEF;
    w[1023] = 0x12345678;
    page_free(b);
    void *d = page_alloc();
    uart_puts("freed b, realloc d=");
    uart_puthex((unsigned long)d);
    uart_puts(d == b ? " (reused)\n" : " (NOT reused)\n");
    int ok = (w[0] == 0xDEADBEEF && w[1023] == 0x12345678) && d == b;
    page_free(a);
    page_free(c);
    page_free(d);
    uart_puts(ok && mem_free == free_before ? "mem test ok (no leak)\n"
                                            : "mem test FAIL\n");

    /* The freestanding string helpers the compiler now relies on. */
    char src[16], dst[16];
    const char *msg = "NeoOS 8.6";
    for (int i = 0; i < 16; i++) { src[i] = 0; dst[i] = 0; }
    memcpy(dst, msg, 10);
    memmove(dst + 2, dst, 10); dst[1] = '[';
    memset(src, 'x', 4); src[4] = 0;
    int ok2 = memcmp(dst, "N[N", 3) == 0 && memcmp(dst + 2, msg, 10) == 0 &&
               dst[12] == 0 && memcmp(src, "xxxx", 4) == 0 && memcmp(src, "xxxy", 4) != 0;
    uart_puts(ok2 ? "string helpers ok\n" : "string helpers FAIL\n");
}

/* Shell output sink: 0 = UART (serial shell), 1 = GUI terminal window.
   term_* are defined in the milestone 8 section below. */
static int out_to_term = 0;
static void term_putc(char c);
static void term_clear(void);
static void sh_putc(char c) { if (out_to_term) term_putc(c); else uart_putc(c); }
static void sh_puts(const char *s) { while (*s) sh_putc(*s++); }
static void sh_putnum(unsigned long v) {
    char buf[24];
    int i = 0;
    if (v == 0) { sh_putc('0'); return; }
    while (v) { buf[i++] = (char)('0' + (v % 10)); v /= 10; }
    while (i) sh_putc(buf[--i]);
}
static void sh_puthexw(unsigned long v, int digits) {
    static const char hex[] = "0123456789abcdef";
    sh_puts("0x");
    for (int i = (digits - 1) * 4; i >= 0; i -= 4) sh_putc(hex[(v >> i) & 0xF]);
}
static void sh_puthex(unsigned long v) { sh_puthexw(v, 16); }

/* ---------- milestone 7: RAM filesystem ---------- */
static int streq(const char *a, const char *b) {
    while (*a && *a == *b) { a++; b++; }
    return *a == *b;
}

#define FS_MAX_FILES 16
#define FS_MAX_PAGES 16
#define FS_NAME_MAX 28
struct fs_file {
    int used;
    char name[FS_NAME_MAX];
    unsigned long size;
    void *pages[FS_MAX_PAGES];
};
static struct fs_file fs_files[FS_MAX_FILES];

static int ram_find(const char *name) {
    if (!name[0]) return -1;
    for (int i = 0; i < FS_MAX_FILES; i++)
        if (fs_files[i].used && streq(fs_files[i].name, name)) return i;
    return -1;
}
static int ram_create(const char *name) {
    int idx = ram_find(name);
    if (idx >= 0) { /* truncate existing */
        for (int p = 0; p < FS_MAX_PAGES; p++)
            if (fs_files[idx].pages[p]) { page_free(fs_files[idx].pages[p]); fs_files[idx].pages[p] = 0; }
        fs_files[idx].size = 0;
        return idx;
    }
    for (int i = 0; i < FS_MAX_FILES; i++) {
        if (!fs_files[i].used) {
            fs_files[i].used = 1;
            int j = 0;
            for (; j < FS_NAME_MAX - 1 && name[j]; j++) fs_files[i].name[j] = name[j];
            fs_files[i].name[j] = 0;
            fs_files[i].size = 0;
            for (int p = 0; p < FS_MAX_PAGES; p++) fs_files[i].pages[p] = 0;
            return i;
        }
    }
    return -1;
}
static int ram_append_byte(int idx, char ch) {
    struct fs_file *f = &fs_files[idx];
    unsigned long pi = f->size / PAGE_SIZE;
    if (pi >= FS_MAX_PAGES) return -1;
    if (!f->pages[pi]) {
        f->pages[pi] = page_alloc();
        if (!f->pages[pi]) return -1;
    }
    ((char *)f->pages[pi])[f->size % PAGE_SIZE] = ch;
    f->size++;
    return 0;
}
static void ram_delete(int idx) {
    for (int p = 0; p < FS_MAX_PAGES; p++)
        if (fs_files[idx].pages[p]) { page_free(fs_files[idx].pages[p]); fs_files[idx].pages[p] = 0; }
    fs_files[idx].used = 0;
    fs_files[idx].size = 0;
}
static int ram_count(void) {
    int n = 0;
    for (int i = 0; i < FS_MAX_FILES; i++) if (fs_files[i].used) n++;
    return n;
}
/* ---------- milestone 8.7: fs backend dispatch (RAM | NEOFS) ----------
   The shell and the GUI talk only to this API; which backend answers is
   decided once at boot (neofs_mount) or by an explicit mkfs. The backend
   is always visible in the boot log and in 'info': silently falling back
   to RAM would look exactly like "I saved it and it vanished". */
#define FS_RAM 0
#define FS_NEOFS 1
static int fs_backend = FS_RAM;
/* Implemented in the virtio-blk / NEOFS section below. */
static int neofs_find(const char *name);
static int neofs_count(void);
static int neofs_entry(int idx, char *name, unsigned long *size);
static int neofs_read(int idx, unsigned long off, char *buf, unsigned long len);
static int neofs_write_all(const char *name, const char *data, unsigned long len);
static int neofs_delete(int idx);
static int neofs_mkfs(void);            /* format + mount; 0 ok, <0 refused */
static unsigned long blk_capacity_mb(void); /* 0 when no disk */
static int blk_present(void);

static int fs_name_ok(const char *name) {
    if (!name[0]) return 0;
    if (streq(name, ".") || streq(name, "..")) return 0;
    for (int i = 0; name[i]; i++) {
        unsigned char c = (unsigned char)name[i];
        if (c < 33 || c > 126 || c == '/') return 0;
    }
    return 1;
}
static int fs_find(const char *name) {
    return fs_backend == FS_NEOFS ? neofs_find(name) : ram_find(name);
}
static int fs_count(void) {
    return fs_backend == FS_NEOFS ? neofs_count() : ram_count();
}
/* Slot idx (0..FS_MAX_FILES-1) -> name/size, 0 when the slot is empty. */
static int fs_entry(int idx, char *name, unsigned long *size) {
    if (fs_backend == FS_NEOFS) return neofs_entry(idx, name, size);
    if (idx < 0 || idx >= FS_MAX_FILES || !fs_files[idx].used) return 0;
    int j = 0;
    for (; j < FS_NAME_MAX - 1 && fs_files[idx].name[j]; j++) name[j] = fs_files[idx].name[j];
    name[j] = 0;
    *size = fs_files[idx].size;
    return 1;
}
static int fs_read(int idx, unsigned long off, char *buf, unsigned long len) {
    if (fs_backend == FS_NEOFS) return neofs_read(idx, off, buf, len);
    if (idx < 0 || idx >= FS_MAX_FILES || !fs_files[idx].used) return -1;
    struct fs_file *f = &fs_files[idx];
    if (off >= f->size) return 0;
    if (len > f->size - off) len = f->size - off;
    for (unsigned long i = 0; i < len; i++) {
        unsigned long o = off + i;
        buf[i] = ((char *)f->pages[o / PAGE_SIZE])[o % PAGE_SIZE];
    }
    return (int)len;
}
/* Whole-file commit. On NEOFS this returns only after the data, the
   directory and the bitmap have all been flushed to disk. */
static int fs_write_all(const char *name, const char *data, unsigned long len) {
    if (!fs_name_ok(name)) return -2;
    if (len > (unsigned long)FS_MAX_PAGES * PAGE_SIZE) return -3;
    if (fs_backend == FS_NEOFS) return neofs_write_all(name, data, len);
    int idx = ram_create(name);
    if (idx < 0) return -1;
    for (unsigned long i = 0; i < len; i++)
        if (ram_append_byte(idx, data[i]) != 0) return -3;
    return 0;
}
static int fs_delete(int idx) {
    if (fs_backend == FS_NEOFS) return neofs_delete(idx);
    if (idx < 0 || idx >= FS_MAX_FILES || !fs_files[idx].used) return -1;
    ram_delete(idx);
    return 0;
}
static const char *fs_backend_name(void) {
    return fs_backend == FS_NEOFS ? "NEOFS (disk)" : "RAM (volatile)";
}

/* Same starter files for both front ends: the serial shell and the GUI
   terminal used to show different filesystems because only the GUI seeded.
   On NEOFS these are written once, by mkfs, never at boot. */
static void fs_seed_all(void) {
    const char *hello = "Hello from NeoOS 8.6!";
    const char *about = "NeoOS: aarch64 toy OS, serial shell + GUI";
    unsigned long hl = 0, al = 0;
    while (hello[hl]) hl++;
    while (about[al]) al++;
    fs_write_all("hello.txt", hello, hl);
    fs_write_all("about.txt", about, al);
}

/* copy the next whitespace-separated token from *cursor into buf. Returns 1
   when the token was longer than buf and had to be cut. The tail of a cut
   token is still consumed here: it used to be left in *cursor, which made it
   the next argument - "write <28-char name> text" created the truncated name
   with "x text" as its contents, and the same happened to 'cat' and 'rm'. */
static int next_token(const char **cursor, char *buf, int bufsz) {
    const char *s = *cursor;
    int i = 0, cut = 0;
    while (*s == ' ' || *s == '\t') s++;
    for (; *s && *s != ' ' && *s != '\t'; s++) {
        if (i < bufsz - 1) buf[i++] = *s;
        else cut = 1;
    }
    buf[i] = 0;
    while (*s == ' ' || *s == '\t') s++;
    *cursor = s;
    return cut;
}

/* ---------- system facts for 'ver' / 'info' ---------- */
static const char *display_name = "none";   /* set by display_init below */
static int vi_count = 0;                    /* set by the virtio-input driver below */

static unsigned long read_midr(void) {
    unsigned long v;
    __asm__ volatile("mrs %0, midr_el1" : "=r"(v));
    return v;
}
static unsigned long read_current_el(void) {
    unsigned long v;
    __asm__ volatile("mrs %0, CurrentEL" : "=r"(v));
    return (v >> 2) & 3;
}
static const char *implementer_name(unsigned int impl) {
    switch (impl) {
        case 0x41: return "ARM";
        case 0x51: return "Qualcomm";
        case 0x53: return "Samsung";
        case 0x4E: return "NVIDIA";
        case 0x61: return "Apple";
        case 0x6D: return "Microsoft";
    }
    return "unknown";
}

/* ---------- PSCI power control (reboot / halt) ----------
   The conduit is HVC when PSCI sits in a vacant EL2 (QEMU virt default)
   and SMC when EL2/EL3 firmware is really there (virtualization=on,
   EDK2 handoff, Vectras). ID_AA64PFR0_EL1.EL2 cannot tell these apart:
   hypervisors mask that field both ways (it can read 0 while running
   under EL2, or nonzero with no EL2 exposed to the guest), so picking
   from it guesses wrong on exactly the machines that differ.

   Order is what makes this safe instead. SMC first: with no EL3 behind
   it, SMC is UNDEF taken at EL1 and the sync handler resumes past it
   (psci_smc_probe), and firmware that answers but refuses returns an
   error in x0. Either way we then try HVC. The reverse order is not
   safe: HVC with a real EL2 above traps into EL2 vectors we do not
   own, and there is no coming back from that. SYSTEM_OFF/RESET never
   return on success, so reaching the HVC means SMC did not work. */
#define PSCI_SYSTEM_OFF   0x84000008UL
#define PSCI_SYSTEM_RESET 0x84000009UL
static void psci_call(unsigned long fn) {
    register unsigned long x0 __asm__("x0") = fn;
    register unsigned long x1 __asm__("x1") = 0;
    register unsigned long x2 __asm__("x2") = 0;
    register unsigned long x3 __asm__("x3") = 0;
    psci_smc_undef = 0;
    psci_smc_probe = 1;
    __asm__ volatile("smc #0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x3) : "memory");
    psci_smc_probe = 0;
    /* SMC returned or was UNDEF: no EL3 PSCI, so the conduit is HVC. */
    x0 = fn; x1 = 0; x2 = 0; x3 = 0;
    __asm__ volatile("hvc #0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x3) : "memory");
}

/* ---------- shell commands ---------- */
static void cmd_help(void) {
    /* Kept under 36 columns so the same text is readable in the GUI
       terminal (37 columns) as well as on an 80-column serial console. */
    sh_puts("NeoOS " NEOOS_VERSION " commands:\n"
            " help           this list\n"
            " ver, uname     version and build\n"
            " echo <text>    print text back\n"
            " clear          clear the screen\n"
            " ls             list files\n"
            " write <n> <t>  write a file\n"
            " cat <name>     show a file\n"
            " rm <name>      delete a file\n"
            " mkfs           format disk\n"
            " mem            page allocator\n"
            " info           system info\n"
            " uptime         time since boot\n"
            " tasks          2 tasks, switches\n"
            " tick on|off    print timer ticks\n"
            " reboot, halt   PSCI reset/off\n");
}
static void cmd_ver(void) {
    sh_puts("NeoOS " NEOOS_VERSION " (" NEOOS_ARCH ", QEMU virt)\n");
    sh_puts("built " __DATE__ " " __TIME__ "\n");
    sh_puts("boot EL");
    sh_putnum(read_current_el());
    sh_puts(", shell: serial" );
    sh_puts(out_to_term ? " + GUI terminal" : "");
    sh_puts("\n");
}
static void cmd_info(void) {
    unsigned long midr = read_midr();
    sh_puts("version  NeoOS " NEOOS_VERSION " (" NEOOS_ARCH ")\n");
    sh_puts("built    " __DATE__ " " __TIME__ "\n");
    sh_puts("cpu      midr=");
    sh_puthex(midr);
    sh_puts(" implementer=");
    sh_puthexw((midr >> 24) & 0xFF, 2);
    sh_puts(" (");
    sh_puts(implementer_name((unsigned int)(midr >> 24) & 0xFF));
    sh_puts(") part=");
    sh_puthexw((midr >> 4) & 0xFFF, 3);
    sh_puts("\n");
    sh_puts("memory   ");
    sh_putnum(mem_pages * PAGE_SIZE / (1024 * 1024));
    sh_puts(" MB managed of ");
    sh_putnum(mem_end > RAM_BASE ? (mem_end - RAM_BASE) / (1024 * 1024) : 0);
    sh_puts(" MB RAM, base ");
    sh_puthex(mem_base);
    sh_puts("\n");
    sh_puts("pages    ");
    sh_putnum(mem_free);
    sh_puts(" free / ");
    sh_putnum(mem_pages);
    sh_puts(" managed\n");
    sh_puts("timer    ");
    sh_putnum(cntfrq);
    sh_puts(" Hz, ");
    sh_putnum(TICK_HZ);
    sh_puts(" ticks/s, ");
    sh_putnum(ticks);
    sh_puts(" ticks, ");
    sh_putnum(uptime_seconds());
    sh_puts(" s up\n");
    sh_puts("sched    2 tasks, ");
    sh_putnum(switches);
    sh_puts(" switches, idle count ");
    sh_putnum(task_b_count);
    sh_puts("\n");
    sh_puts("display  ");
    sh_puts(display_name);
    sh_puts(", virtio-input ");
    sh_putnum((unsigned long)vi_count);
    sh_puts("\n");
    sh_puts("fs       ");
    sh_puts(fs_backend_name());
    sh_puts(", ");
    sh_putnum((unsigned long)fs_count());
    sh_puts(" files\n");
    sh_puts("disk     ");
    if (blk_present()) {
        sh_putnum(blk_capacity_mb());
        sh_puts(" MB (virtio-blk)\n");
    } else {
        sh_puts("none\n");
    }
}
static void cmd_uptime(void) {
    unsigned long t = uptime_seconds();
    unsigned long h = t / 3600, m = (t / 60) % 60, s = t % 60;
    sh_puts("up ");
    sh_putnum(h);
    sh_puts("h ");
    sh_putnum(m);
    sh_puts("m ");
    sh_putnum(s);
    sh_puts("s (");
    sh_putnum(ticks);
    sh_puts(" ticks at ");
    sh_putnum(TICK_HZ);
    sh_puts(" Hz, counter ");
    sh_putnum(cntfrq);
    sh_puts(" Hz)\n");
}
static void cmd_tasks(void) {
    sh_puts("task 0  shell/current\n");
    sh_puts("task 1  idle counter = ");
    sh_putnum(task_b_count);
    sh_puts("\ncontext switches = ");
    sh_putnum(switches);
    sh_puts("\n");
}

static void shell_exec(char *line) {
    const char *cur = line;
    char cmd[32];
    if (next_token(&cur, cmd, sizeof(cmd))) { sh_puts("command too long\n"); return; }
    if (!cmd[0]) return;
    if (streq(cmd, "help") || streq(cmd, "?")) {
        cmd_help();
    } else if (streq(cmd, "ver") || streq(cmd, "version") || streq(cmd, "uname")) {
        cmd_ver();
    } else if (streq(cmd, "echo")) {
        sh_puts(cur);
        sh_putc('\n');
    } else if (streq(cmd, "clear") || streq(cmd, "cls")) {
        if (out_to_term) term_clear();
        else sh_puts("\x1b[2J\x1b[H");   /* ANSI: erase display, home cursor */
    } else if (streq(cmd, "ls")) {
        char arg[FS_NAME_MAX];
        if (next_token(&cur, arg, sizeof(arg))) { sh_puts("usage: ls [/]\n"); return; }
        if (arg[0] && !streq(arg, "/")) { sh_puts("usage: ls [/]\n"); return; }
        int any = 0;
        for (int i = 0; i < FS_MAX_FILES; i++) {
            char name[FS_NAME_MAX];
            unsigned long size = 0;
            if (fs_entry(i, name, &size)) {
                sh_puts(name);
                sh_puts("  ");
                sh_putnum(size);
                sh_puts(" bytes\n");
                any = 1;
            }
        }
        if (!any) sh_puts("(no files)\n");
    } else if (streq(cmd, "write")) {
        char name[FS_NAME_MAX];
        if (next_token(&cur, name, sizeof(name))) { sh_puts("file name too long\n"); return; }
        if (!name[0]) { sh_puts("usage: write <name> <text>\n"); return; }
        if (!fs_name_ok(name)) { sh_puts("bad file name\n"); return; }
        unsigned long len = 0;
        while (cur[len]) len++;
        int rc = fs_write_all(name, cur, len);
        if (rc == 0) sh_puts("ok\n");
        else if (rc == -3) sh_puts("file full (64KB limit)\n");
        else if (rc == -2) sh_puts("bad file name\n");
        else sh_puts("write failed\n");
    } else if (streq(cmd, "cat")) {
        char name[FS_NAME_MAX];
        if (next_token(&cur, name, sizeof(name))) { sh_puts("file name too long\n"); return; }
        int idx = fs_find(name);
        if (idx < 0) { sh_puts("no such file\n"); return; }
        char last = '\n';
        unsigned long off = 0;
        for (;;) {
            char chunk[256];
            int n = fs_read(idx, off, chunk, sizeof(chunk));
            if (n < 0) { sh_puts("read failed\n"); return; }
            if (n == 0) break;
            for (int i = 0; i < n; i++) { last = chunk[i]; sh_putc(last); }
            off += (unsigned long)n;
        }
        if (last != '\n') sh_putc('\n');
    } else if (streq(cmd, "rm")) {
        char name[FS_NAME_MAX];
        if (next_token(&cur, name, sizeof(name))) { sh_puts("file name too long\n"); return; }
        int idx = fs_find(name);
        if (idx < 0) { sh_puts("no such file\n"); return; }
        if (fs_delete(idx) != 0) { sh_puts("remove failed\n"); return; }
        sh_puts("removed\n");
    } else if (streq(cmd, "mkfs")) {
        int rc = neofs_mkfs();
        if (rc == 0) {
            fs_seed_all();
            sh_puts("NEOFS formatted and mounted\n");
        } else if (rc == -2) {
            sh_puts("already NEOFS; mkfs refused\n");
        } else if (rc == -3) {
            sh_puts("disk is read-only\n");
        } else {
            sh_puts("no disk to format\n");
        }
    } else if (streq(cmd, "mem")) {
        sh_putnum(mem_free);
        sh_puts(" pages free of ");
        sh_putnum(mem_pages);
        sh_puts(" (");
        sh_putnum(mem_free * PAGE_SIZE / (1024 * 1024));
        sh_puts(" MB free)\n");
    } else if (streq(cmd, "info")) {
        cmd_info();
    } else if (streq(cmd, "uptime")) {
        cmd_uptime();
    } else if (streq(cmd, "tasks")) {
        cmd_tasks();
    } else if (streq(cmd, "tick")) {
        char arg[8];
        (void)next_token(&cur, arg, sizeof(arg));
        if (streq(arg, "on")) tick_print = 1;
        else if (streq(arg, "off")) tick_print = 0;
        sh_puts(tick_print ? "tick printing on\n" : "tick printing off\n");
    } else if (streq(cmd, "reboot")) {
        sh_puts("rebooting via PSCI...\n");
        psci_call(PSCI_SYSTEM_RESET);
        sh_puts("PSCI reset returned - reboot unavailable\n");
    } else if (streq(cmd, "halt") || streq(cmd, "poweroff")) {
        sh_puts("powering off via PSCI...\n");
        psci_call(PSCI_SYSTEM_OFF);
        sh_puts("PSCI power off returned - halt unavailable\n");
    } else {
        sh_puts("unknown command: ");
        sh_puts(cmd);
        sh_puts("  (try 'help')\n");
    }
}

/* Serial shell. Line editing is done here rather than by the terminal: the
   console is raw, so backspace/Ctrl-C/Ctrl-U have to be handled by us. */
static int inq_pop(void);   /* defined with the GUI input queue below */
static void shell(void) {
    char line[128];
    while (inq_pop() >= 0) { }   /* drop keys the GUI terminal already handled */
    uart_puts("NeoOS " NEOOS_VERSION " shell. Type 'help'.\n");
    for (;;) {
        uart_puts("neo> ");
        int n = 0, esc = 0;
        for (;;) {
            int c = inq_pop();
            if (c < 0) c = (int)(unsigned char)uart_getc();
            if (esc) { esc--; continue; }        /* swallow arrow-key sequences */
            if (c == 27) { esc = 2; continue; }
            if (c == '\r' || c == '\n') { uart_putc('\n'); break; }
            if (c == 8 || c == 127) {            /* backspace */
                if (n) { n--; uart_puts("\b \b"); }
                continue;
            }
            if (c == 3) {                        /* Ctrl-C: drop the line */
                uart_puts("^C\n");
                n = 0;
                break;
            }
            if (c == 21) {                       /* Ctrl-U: erase the line */
                while (n) { n--; uart_puts("\b \b"); }
                continue;
            }
            if (c < 32 || c > 126) continue;     /* printable ASCII only */
            if (n < (int)sizeof(line) - 1) {
                line[n++] = (char)c;
                uart_putc((char)c);
            }
        }
        line[n] = 0;
        if (n) shell_exec(line);
    }
}
/* ---------- milestone 8: virtio-input, window manager, GUI apps ---------- */
static int gui_dirty = 1;
static int mouse_x = 512, mouse_y = 384, mouse_btn = 0;

/* --- input queue (virtio keyboard + UART both feed this) --- */
static char inq[128];
static int inq_head = 0, inq_tail = 0;
static void inq_push(char c) {
    int n = (inq_tail + 1) % 128;
    if (n != inq_head) { inq[inq_tail] = c; inq_tail = n; }
}
static int inq_pop(void) {
    if (inq_head == inq_tail) return -1;
    char c = inq[inq_head];
    inq_head = (inq_head + 1) % 128;
    return (int)(unsigned char)c;
}

/* --- keyboard translation (Linux keycodes -> ASCII) --- */
static int kb_shift = 0;
static const char kb_map[58] = {
    0, 27, '1', '2', '3', '4', '5', '6', '7', '8', '9', '0', '-', '=', 8, 9,
    'q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p', '[', ']', '\n', 0,
    'a', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l', ';', '\'', '`', 0, '\\',
    'z', 'x', 'c', 'v', 'b', 'n', 'm', ',', '.', '/', 0, '*', 0, ' '
};
static char kb_shifted(char c) {
    if (c >= 'a' && c <= 'z') return (char)(c - 32);
    switch (c) {
        case '1': return '!'; case '2': return '@'; case '3': return '#';
        case '4': return '$'; case '5': return '%'; case '6': return '^';
        case '7': return '&'; case '8': return '*'; case '9': return '(';
        case '0': return ')'; case '-': return '_'; case '=': return '+';
        case '[': return '{'; case ']': return '}'; case ';': return ':';
        case '\'': return '"'; case '`': return '~'; case '\\': return '|';
        case ',': return '<'; case '.': return '>'; case '/': return '?';
    }
    return c;
}
static void kb_event(unsigned int code, int value) {
    if (code == 42 || code == 54) { kb_shift = (value != 0); return; }
    if (value == 0 || code >= 58) return; /* key up / out of map */
    char c = kb_map[code];
    if (kb_shift) c = kb_shifted(c);
    if (c) inq_push(c);
}

/* --- terminal window text grid --- */
#define TERM_COLS 37
#define TERM_ROWS 18
static char tgrid[TERM_ROWS][TERM_COLS];
static int tcur_x = 0, tcur_y = 0;

static void term_clear(void) {
    for (int y = 0; y < TERM_ROWS; y++)
        for (int x = 0; x < TERM_COLS; x++) tgrid[y][x] = ' ';
    tcur_x = 0;
    tcur_y = 0;
}
static void term_scroll(void) {
    for (int y = 0; y < TERM_ROWS - 1; y++)
        for (int x = 0; x < TERM_COLS; x++) tgrid[y][x] = tgrid[y + 1][x];
    for (int x = 0; x < TERM_COLS; x++) tgrid[TERM_ROWS - 1][x] = ' ';
}
static void term_putc(char c) {
    if (c == '\n') { tcur_x = 0; tcur_y++; }
    else if (c == '\r') { tcur_x = 0; }
    else if (c >= 32 && c < 127) {
        tgrid[tcur_y][tcur_x] = c;
        if (++tcur_x >= TERM_COLS) { tcur_x = 0; tcur_y++; }
    }
    if (tcur_y >= TERM_ROWS) { term_scroll(); tcur_y = TERM_ROWS - 1; }
    gui_dirty = 1;
}
static void term_puts(const char *s) { while (*s) term_putc(*s++); }

static char term_line[128];
static int term_line_len = 0;
static void term_erase(void) {
    if (tcur_x > 0) tcur_x--;
    else if (tcur_y > 0) { tcur_y--; tcur_x = TERM_COLS - 1; }
    tgrid[tcur_y][tcur_x] = ' ';
    gui_dirty = 1;
}
static void term_key(char c) {
    if (c == '\n') {
        term_putc('\n');
        term_line[term_line_len] = 0;
        if (term_line_len > 0) {
            out_to_term = 1;
            shell_exec(term_line);
            out_to_term = 0;
        }
        term_line_len = 0;
        term_puts("neo> ");
    } else if (c == 8 || c == 127) {
        if (term_line_len > 0) { term_line_len--; term_erase(); }
    } else if (c >= 32 && c < 127) {
        if (term_line_len < 127) { term_line[term_line_len++] = c; term_putc(c); }
    }
    gui_dirty = 1;
}

/* --- window manager --- */
enum { W_TERM, W_INFO, W_FILES, W_SETTINGS };
struct window { int x, y, w, h, kind; const char *title; };
static struct window wins[4];
static int zord[4]; /* draw order: zord[3] is topmost (focused) */
static int drag_win = -1, drag_dx = 0, drag_dy = 0;
static unsigned int desktop_color = 0x00101828;
static const unsigned int swatches[4] = {0x00101828, 0x00142A18, 0x002A1830, 0x00332A18};
static const char *swatch_names[4] = {"Navy", "Forest", "Plum", "Bronze"};
static int swatch_sel = 0;

static void wm_init(void) {
    wins[W_TERM] = (struct window){24, 48, 624, 330, W_TERM, "Terminal"};
    wins[W_INFO] = (struct window){664, 48, 336, 176, W_INFO, "System Info"};
    wins[W_FILES] = (struct window){664, 248, 336, 200, W_FILES, "Files"};
    wins[W_SETTINGS] = (struct window){300, 428, 340, 180, W_SETTINGS, "Settings"};
    zord[0] = W_INFO; zord[1] = W_FILES; zord[2] = W_SETTINGS; zord[3] = W_TERM;
}
static void wm_raise(int wi) {
    int pos = 0;
    for (int i = 0; i < 4; i++) if (zord[i] == wi) pos = i;
    for (int i = pos; i < 3; i++) zord[i] = zord[i + 1];
    zord[3] = wi;
}
static void settings_click(struct window *w, int x, int y) {
    for (int i = 0; i < 4; i++) {
        int sx = w->x + 16 + i * 56, sy = w->y + 62;
        if (x >= sx && x < sx + 44 && y >= sy && y < sy + 44) {
            swatch_sel = i;
            desktop_color = swatches[i];
        }
    }
}
static void wm_press(int x, int y) {
    for (int zi = 3; zi >= 0; zi--) {
        int wi = zord[zi];
        struct window *w = &wins[wi];
        if (x >= w->x && x < w->x + w->w && y >= w->y && y < w->y + w->h) {
            wm_raise(wi);
            if (y < w->y + 22) {
                drag_win = wi;
                drag_dx = x - w->x;
                drag_dy = y - w->y;
            } else if (w->kind == W_SETTINGS) {
                settings_click(w, x, y);
            }
            gui_dirty = 1;
            return;
        }
    }
}
static void wm_release(void) { drag_win = -1; gui_dirty = 1; }
static void wm_drag_update(void) {
    if (drag_win < 0) return;
    struct window *w = &wins[drag_win];
    int nx = mouse_x - drag_dx, ny = mouse_y - drag_dy;
    if (nx < 0) nx = 0;
    if (nx > FB_W - 80) nx = FB_W - 80;
    if (ny < 28) ny = 28;
    if (ny > FB_H - 40) ny = FB_H - 40;
    w->x = nx;
    w->y = ny;
}

static void buf_add(char *b, int cap, const char *s) {
    int i = 0;
    while (b[i]) i++;
    while (*s && i < cap - 1) b[i++] = *s++;
    b[i] = 0;
}
static void buf_addnum(char *b, int cap, unsigned long v) {
    char tmp[24];
    u2s(v, tmp);
    buf_add(b, cap, tmp);
}
static void rect_outline(int x, int y, int w, int h, unsigned int color) {
    fill_rect(x, y, w, 2, color);
    fill_rect(x, y + h - 2, w, 2, color);
    fill_rect(x, y, 2, h, color);
    fill_rect(x + w - 2, y, 2, h, color);
}

static void draw_term_content(struct window *w, int focused) {
    for (int r = 0; r < TERM_ROWS; r++)
        for (int c = 0; c < TERM_COLS; c++) {
            char ch = tgrid[r][c];
            if (ch != ' ')
                draw_char(w->x + 8 + c * 16, w->y + 27 + r * 16, ch, 2, 0x00A8E6A0);
        }
    if (focused)
        fill_rect(w->x + 8 + tcur_x * 16, w->y + 27 + tcur_y * 16 + 14, 14, 2, 0x00A8E6A0);
}
static void draw_info_content(struct window *w) {
    char buf[48], clk[12];
    int x = w->x + 12, y = w->y + 30;
    draw_text(x, y, "NeoOS 8.6 GUI", 2, 0x00FFFFFF); y += 20;
    clock_str(uptime_seconds(), clk);
    buf[0] = 0; buf_add(buf, sizeof(buf), "Uptime "); buf_add(buf, sizeof(buf), clk);
    draw_text(x, y, buf, 2, 0x00C0D8E8); y += 20;
    buf[0] = 0; buf_add(buf, sizeof(buf), "Free pages "); buf_addnum(buf, sizeof(buf), mem_free);
    draw_text(x, y, buf, 2, 0x00C0D8E8); y += 20;
    buf[0] = 0; buf_add(buf, sizeof(buf), "Free RAM "); buf_addnum(buf, sizeof(buf), mem_free / 256); buf_add(buf, sizeof(buf), " MB");
    draw_text(x, y, buf, 2, 0x00C0D8E8); y += 20;
    draw_text(x, y, "Tasks 2 (preemptive)", 2, 0x00C0D8E8); y += 20;
    buf[0] = 0; buf_add(buf, sizeof(buf), "Mouse "); buf_addnum(buf, sizeof(buf), (unsigned long)mouse_x);
    buf_add(buf, sizeof(buf), ", "); buf_addnum(buf, sizeof(buf), (unsigned long)mouse_y);
    draw_text(x, y, buf, 2, 0x00C0D8E8);
}
static void draw_files_content(struct window *w) {
    int y = w->y + 30, any = 0;
    for (int i = 0; i < FS_MAX_FILES; i++) {
        char name[FS_NAME_MAX];
        unsigned long size = 0;
        if (!fs_entry(i, name, &size)) continue;
        if (y + 16 > w->y + w->h - 6) break;
        any = 1;
        char buf[48];
        buf[0] = 0;
        buf_add(buf, sizeof(buf), name);
        buf_add(buf, sizeof(buf), "  ");
        buf_addnum(buf, sizeof(buf), size);
        buf_add(buf, sizeof(buf), " B");
        draw_text(w->x + 12, y, buf, 2, 0x00D8E8F0);
        y += 20;
    }
    if (!any) draw_text(w->x + 12, y, "(no files)", 2, 0x00809098);
}
static void draw_settings_content(struct window *w) {
    draw_text(w->x + 16, w->y + 32, "Desktop background", 2, 0x00FFFFFF);
    for (int i = 0; i < 4; i++) {
        int sx = w->x + 16 + i * 56, sy = w->y + 62;
        fill_rect(sx, sy, 44, 44, swatches[i]);
        if (i == swatch_sel) rect_outline(sx - 2, sy - 2, 48, 48, 0x00FFFFFF);
    }
    draw_text(w->x + 16, w->y + 122, swatch_names[swatch_sel], 2, 0x00C0D0D8);
}

static const char *cursor_shape[16] = {
    "X...........", "XX..........", "XXX.........", "XXXX........",
    "XXXXX.......", "XXXXXX......", "XXXXXXX.....", "XXXXXXXX....",
    "XXXXXXXXX...", "XXXXXXXXXX..", "XXXXXX......", "XXX.XXX.....",
    "XX...XXX....", "X.....XXX...", "......XXX...", "......XX...."
};
static void draw_cursor(void) {
    for (int pass = 0; pass < 2; pass++) {
        unsigned int col = pass == 0 ? 0x00000000 : 0x00FFFFFF;
        int o = pass == 0 ? 1 : 0;
        for (int r = 0; r < 16; r++)
            for (int c = 0; c < 12; c++)
                if (cursor_shape[r][c] == 'X')
                    draw_pixel(mouse_x + o + c, mouse_y + o + r, col);
    }
}

static void wm_redraw(void) {
    fill_rect(0, 0, FB_W, FB_H, desktop_color);
    fill_rect(0, 0, FB_W, 26, 0x00202838);
    draw_text(10, 5, "NeoOS", 2, 0x00FFFFFF);
    char clk[12];
    clock_str(uptime_seconds(), clk);
    draw_text(FB_W - 10 - text_w(clk, 2), 5, clk, 2, 0x00C0D8E8);
    for (int zi = 0; zi < 4; zi++) {
        struct window *w = &wins[zord[zi]];
        int foc = (zi == 3);
        fill_rect(w->x, w->y, w->w, w->h, 0x00607080);
        fill_rect(w->x + 1, w->y + 1, w->w - 2, 21, foc ? 0x002A5A8A : 0x00304050);
        draw_text(w->x + 8, w->y + 4, w->title, 2, 0x00FFFFFF);
        fill_rect(w->x + 1, w->y + 22, w->w - 2, w->h - 23, 0x000E1418);
        switch (w->kind) {
            case W_TERM: draw_term_content(w, foc); break;
            case W_INFO: draw_info_content(w); break;
            case W_FILES: draw_files_content(w); break;
            case W_SETTINGS: draw_settings_content(w); break;
        }
    }
    draw_cursor();
}

/* --- milestone 8.7 stage 0: common virtio-mmio transport ---
   Input and GPU each used to carry their own copy of the queue setup;
   blk (and later net) would have been copies three and four. The ring
   layout below is the wire layout: desc[qn], then avail (flags, idx,
   ring[qn], used_event), then used, aligned. The C structs reserve the
   maximum ring size; the device only ever touches the first qn entries
   plus the event field right after them. */
#define VQ_MAX_QN 32
struct vring_desc { unsigned long long addr; unsigned int len; unsigned short flags, next; };
struct vring_avail { unsigned short flags, idx, ring[VQ_MAX_QN], used_event; };
struct vring_used_elem { unsigned int id, len; };
struct vring_used { unsigned short flags, idx; struct vring_used_elem ring[VQ_MAX_QN]; unsigned short avail_event; };
struct vq {
    struct vring_desc *desc;
    struct vring_avail *avail;
    struct vring_used *used;
    int qn;
    unsigned short avail_idx, used_idx;
};

/* The nth transport (0-based) whose MagicValue and DeviceID match, or 0.
   QEMU virt: 32 windows at 0x0a000000 + 0x200*i, filled from the top
   slot down; probing past 0x0a004000 takes a synchronous external abort. */
static volatile unsigned int *vmmio_find_n(unsigned int device_id, int n) {
    for (int i = 0; i < 32; i++) {
        volatile unsigned int *r =
            (volatile unsigned int *)(0x0a000000UL + 0x200UL * (unsigned long)i);
        if (r[0] != 0x74726976) continue;        /* MagicValue "virt" */
        if (r[0x08 / 4] != device_id) continue;  /* DeviceID */
        if (n-- == 0) return r;
    }
    return 0;
}
/* Reset -> ACK -> DRIVER -> feature negotiation -> FEATURES_OK check.
   want0/want1 are the driver features we would like; only the bits the
   device offers are accepted, and the negotiated word 0 is returned via
   got0 (when non-NULL) so callers can see e.g. FLUSH / RO. The caller
   sets DRIVER_OK after its queues are up. Returns the transport version
   (1 legacy, >=2 modern) or -1. */
static int vmmio_init(volatile unsigned int *r, unsigned int want0,
                      unsigned int want1, unsigned int *got0) {
    int version = (int)r[0x04 / 4];
    r[0x70 / 4] = 0; /* Status: reset */
    for (int i = 0; i < 100000 && r[0x70 / 4] != 0; i++) { }
    r[0x70 / 4] = 1;  /* ACKNOWLEDGE */
    r[0x70 / 4] |= 2; /* DRIVER */
    if (version == 1) {
        unsigned int offered = r[0x10 / 4]; /* DeviceFeatures (legacy) */
        unsigned int accept = want0 & offered;
        r[0x20 / 4] = accept;               /* DriverFeatures */
        if (got0) *got0 = accept;
    } else {
        r[0x14 / 4] = 0;                    /* DeviceFeaturesSel word 0 */
        unsigned int offered0 = r[0x10 / 4];
        unsigned int accept0 = want0 & offered0;
        r[0x24 / 4] = 0; r[0x20 / 4] = accept0;
        r[0x24 / 4] = 1; r[0x20 / 4] = want1; /* word 1: VIRTIO_F_VERSION_1 */
        if (got0) *got0 = accept0;
        r[0x70 / 4] |= 8; /* FEATURES_OK */
        if (!(r[0x70 / 4] & 8)) return -1;
    }
    return version;
}
/* Set up one virtqueue in caller-provided memory (page aligned, at least
   8KB for qn <= 32). Handles both transports: legacy QueuePFN (with
   GuestPageSize programmed first: QEMU defaults guest_page_shift to 0
   and would treat the PFN itself as the queue address) and modern
   descriptor/avail/used addresses + QueueReady. */
static int vq_setup(volatile unsigned int *r, int version, int queue_index,
                    int qn, unsigned char *mem, struct vq *q) {
    if (qn <= 0 || qn > VQ_MAX_QN) return -1;
    r[0x30 / 4] = (unsigned int)queue_index; /* QueueSel */
    if (r[0x34 / 4] == 0) return -1;         /* QueueNumMax */
    if ((int)r[0x34 / 4] < qn) return -1;
    r[0x38 / 4] = (unsigned int)qn;          /* QueueNum */
    unsigned int align = (version == 1) ? r[0x3C / 4] : 4096; /* QueueAlign */
    if (align == 0) align = 4096;
    unsigned int avail_off = (unsigned int)qn * 16;
    unsigned int used_off = avail_off + 6 + 2 * (unsigned int)qn;
    used_off = (used_off + align - 1) & ~(align - 1);
    q->desc = (struct vring_desc *)mem;
    q->avail = (struct vring_avail *)(mem + avail_off);
    q->used = (struct vring_used *)(mem + used_off);
    q->qn = qn;
    q->avail->flags = 0;
    q->avail->idx = 0;
    q->used->flags = 0;
    q->used->idx = 0;
    q->avail_idx = 0;
    q->used_idx = 0;
    __asm__ volatile("dmb sy" ::: "memory");
    if (version == 1) {
        r[0x28 / 4] = 4096; /* VIRTIO_MMIO_GUEST_PAGE_SIZE */
        r[0x40 / 4] = (unsigned int)((unsigned long)mem / 4096); /* QueuePFN */
    } else {
        unsigned long m = (unsigned long)mem;
        unsigned long a = (unsigned long)q->avail, u = (unsigned long)q->used;
        r[0x80 / 4] = (unsigned int)m;         r[0x84 / 4] = (unsigned int)(m >> 32);
        r[0x90 / 4] = (unsigned int)a;         r[0x94 / 4] = (unsigned int)(a >> 32);
        r[0xA0 / 4] = (unsigned int)u;         r[0xA4 / 4] = (unsigned int)(u >> 32);
        r[0x44 / 4] = 1; /* QueueReady */
    }
    return 0;
}
static void vq_kick(volatile unsigned int *r, int queue_index) {
    __asm__ volatile("dmb sy" ::: "memory");
    r[0x50 / 4] = (unsigned int)queue_index; /* QueueNotify */
}
/* Collect one completion. Returns 1 and fills id/len, or 0 if none yet. */
static int vq_poll_used(struct vq *q, unsigned int *id, unsigned int *len) {
    __asm__ volatile("dmb sy" ::: "memory");
    if (q->used_idx == q->used->idx) return 0;
    struct vring_used_elem e = q->used->ring[q->used_idx % q->qn];
    q->used_idx++;
    *id = e.id;
    *len = e.len;
    return 1;
}
static void vmmio_ack_irq(volatile unsigned int *r) {
    unsigned int isr = r[0x60 / 4]; /* InterruptStatus */
    if (isr) r[0x64 / 4] = isr;     /* InterruptACK */
}

/* --- virtio-input driver (virtio-mmio, event queue, polled) --- */
#define VI_QN 32
struct vi_event { unsigned short type, code; unsigned int value; };
struct vi_dev {
    volatile unsigned int *r;
    int version, is_tablet, is_keyboard;
    int abs_min_x, abs_max_x, abs_min_y, abs_max_y;
    struct vi_event ev[VI_QN];
    struct vq q;
};
static unsigned char vq_mem[2][8192] __attribute__((aligned(4096)));
static struct vi_dev vi_devs[2];

static int str_contains(const char *s, const char *sub) {
    for (int i = 0; s[i]; i++) {
        int j = 0;
        while (sub[j] && s[i + j] == sub[j]) j++;
        if (!sub[j]) return 1;
    }
    return 0;
}
static unsigned char vi_cfg_rd8(struct vi_dev *d, unsigned int off) {
    return *(volatile unsigned char *)((unsigned long)d->r + 0x100 + off);
}
static void vi_cfg_wr8(struct vi_dev *d, unsigned int off, unsigned char v) {
    *(volatile unsigned char *)((unsigned long)d->r + 0x100 + off) = v;
}
static unsigned int vi_cfg_rd32(struct vi_dev *d, unsigned int off) {
    return *(volatile unsigned int *)((unsigned long)d->r + 0x100 + off);
}
static void vi_read_name(struct vi_dev *d, char *buf, int bufsz) {
    vi_cfg_wr8(d, 0, 0x01); /* VIRTIO_INPUT_CFG_ID_NAME */
    vi_cfg_wr8(d, 1, 0);
    int sz = vi_cfg_rd8(d, 2);
    if (sz > bufsz - 1) sz = bufsz - 1;
    if (sz < 0) sz = 0;
    for (int i = 0; i < sz; i++) buf[i] = (char)vi_cfg_rd8(d, 8 + i);
    buf[sz] = 0;
}
static void vi_abs_info(struct vi_dev *d, int axis, int *mn, int *mx) {
    vi_cfg_wr8(d, 0, 0x12); /* VIRTIO_INPUT_CFG_ABS_INFO */
    vi_cfg_wr8(d, 1, (unsigned char)axis);
    *mn = (int)vi_cfg_rd32(d, 8);
    *mx = (int)vi_cfg_rd32(d, 12);
}

static int vi_setup_queue(struct vi_dev *d, unsigned char *mem) {
    if (vq_setup(d->r, d->version, 0, VI_QN, mem, &d->q) != 0) return -1;
    for (int i = 0; i < VI_QN; i++) {
        d->q.desc[i].addr = (unsigned long)&d->ev[i];
        d->q.desc[i].len = 8;
        d->q.desc[i].flags = 2; /* VRING_DESC_F_WRITE */
        d->q.desc[i].next = 0;
        d->q.avail->ring[i] = (unsigned short)i;
    }
    __asm__ volatile("dmb sy" ::: "memory");
    d->q.avail_idx = VI_QN;
    d->q.avail->idx = VI_QN;
    return 0;
}

static void vi_handle_event(struct vi_dev *d, struct vi_event *ev) {
    if (d->is_tablet) {
        if (ev->type == 3) { /* EV_ABS */
            if (ev->code == 0) { /* ABS_X */
                long range = (long)d->abs_max_x - d->abs_min_x;
                if (range <= 0) range = 32767;
                long v = (long)(int)ev->value - d->abs_min_x;
                int px = (int)(v * (FB_W - 1) / range);
                mouse_x = px < 0 ? 0 : (px > FB_W - 1 ? FB_W - 1 : px);
                wm_drag_update();
                gui_dirty = 1;
            } else if (ev->code == 1) { /* ABS_Y */
                long range = (long)d->abs_max_y - d->abs_min_y;
                if (range <= 0) range = 32767;
                long v = (long)(int)ev->value - d->abs_min_y;
                int py = (int)(v * (FB_H - 1) / range);
                mouse_y = py < 0 ? 0 : (py > FB_H - 1 ? FB_H - 1 : py);
                wm_drag_update();
                gui_dirty = 1;
            }
        } else if (ev->type == 1 && ev->code == 0x110) { /* BTN_LEFT */
            int v = ev->value ? 1 : 0;
            if (v != mouse_btn) {
                mouse_btn = v;
                if (v) wm_press(mouse_x, mouse_y); else wm_release();
                gui_dirty = 1;
            }
        }
    } else if (d->is_keyboard) {
        if (ev->type == 1) kb_event(ev->code, (int)ev->value); /* EV_KEY */
    }
}

static void vi_poll(struct vi_dev *d) {
    vmmio_ack_irq(d->r);
    int kicked = 0;
    unsigned int id, len;
    while (vq_poll_used(&d->q, &id, &len)) {
        struct vi_event ev = d->ev[id % VI_QN];
        vi_handle_event(d, &ev);
        d->q.avail->ring[d->q.avail_idx % VI_QN] = (unsigned short)(id % VI_QN);
        __asm__ volatile("dmb sy" ::: "memory");
        d->q.avail_idx++;
        d->q.avail->idx = d->q.avail_idx;
        kicked = 1;
    }
    if (kicked) vq_kick(d->r, 0);
}

static void vi_init_one(volatile unsigned int *r) {
    if (vi_count >= 2) return;
    struct vi_dev *d = &vi_devs[vi_count];
    d->r = r;
    d->is_tablet = 0;
    d->is_keyboard = 0;
    d->version = vmmio_init(r, 0, 1, 0);
    if (d->version < 0) { uart_puts("virtio-input: features rejected\n"); return; }
    if (vi_setup_queue(d, vq_mem[vi_count]) != 0) {
        uart_puts("virtio-input: no event queue\n");
        return;
    }
    r[0x70 / 4] |= 4; /* DRIVER_OK */
    vq_kick(r, 0);
    char name[64];
    vi_read_name(d, name, sizeof(name));
    d->is_tablet = str_contains(name, "Tablet");
    d->is_keyboard = str_contains(name, "Keyboard");
    if (!d->is_tablet && !d->is_keyboard) {
        int mn, mx;
        vi_abs_info(d, 0, &mn, &mx);
        if (mx > 0) d->is_tablet = 1; else d->is_keyboard = 1;
    }
    if (d->is_tablet) {
        vi_abs_info(d, 0, &d->abs_min_x, &d->abs_max_x);
        vi_abs_info(d, 1, &d->abs_min_y, &d->abs_max_y);
        if (d->abs_max_x <= d->abs_min_x) { d->abs_min_x = 0; d->abs_max_x = 32767; }
        if (d->abs_max_y <= d->abs_min_y) { d->abs_min_y = 0; d->abs_max_y = 32767; }
    }
    uart_puts("virtio-input: ");
    uart_puts(name[0] ? name : "(unnamed)");
    uart_puts(d->is_tablet ? " [tablet]\n" : " [keyboard]\n");
    vi_count++;
}
static void vi_init(void) {
    for (int n = 0; n < 2; n++) {
        volatile unsigned int *r = vmmio_find_n(18, n); /* DeviceID: input */
        if (!r) break;
        vi_init_one(r);
    }
    if (vi_count == 0) uart_puts("virtio-input: none (UART input only)\n");
}

/* --- milestone 8.2: virtio-gpu display (tried first; ramfb is fallback) ---
   Minimal 2D path over the control virtqueue: create a 1024x768 resource
   backed by the same static fb[] the ramfb path uses, bind it to scanout 0,
   and push pixels with TRANSFER_TO_HOST_2D + RESOURCE_FLUSH after redraws.
   Same virtio-mmio transport handling as the input driver above (legacy
   QueuePFN and modern address+QueueReady paths). Commands are synchronous:
   one descriptor chain (request + writable response), polled to completion. */
#define GPU_QN 16
#define GPU_CMD_GET_DISPLAY_INFO 0x0100
#define GPU_CMD_RESOURCE_CREATE_2D 0x0101
#define GPU_CMD_SET_SCANOUT 0x0103
#define GPU_CMD_RESOURCE_FLUSH 0x0104
#define GPU_CMD_TRANSFER_TO_HOST_2D 0x0105
#define GPU_CMD_RESOURCE_ATTACH_BACKING 0x0106
#define GPU_RESP_OK_NODATA 0x1100
#define GPU_RESP_OK_DISPLAY_INFO 0x1101
#define GPU_FORMAT_B8G8R8X8 2 /* memory bytes B,G,R,X == our XRGB8888 words */

struct gpu_hdr { unsigned int type, flags; unsigned long long fence; unsigned int ctx, pad; };
static unsigned char gpu_qmem[8192] __attribute__((aligned(4096)));
static unsigned char gpu_req[64] __attribute__((aligned(16)));
static unsigned char gpu_resp[512] __attribute__((aligned(16)));
static volatile unsigned int *gpu_r = 0;
static struct vq gpu_q;
static int gpu_active = 0;

static void gpu_put32(unsigned int off, unsigned int v) { *(unsigned int *)(gpu_req + off) = v; }
static void gpu_put64(unsigned int off, unsigned long long v) { *(unsigned long long *)(gpu_req + off) = v; }
static unsigned int gpu_resp32(unsigned int off) { return *(unsigned int *)(gpu_resp + off); }

/* Run one control command. The caller fills the request body at gpu_req+24;
   req_extra is the body length. Returns the response type, or -1 on timeout. */
static int gpu_cmd(unsigned int type, unsigned int req_extra, unsigned int resp_len) {
    for (unsigned int i = 0; i < sizeof(gpu_resp); i++) gpu_resp[i] = 0;
    struct gpu_hdr *h = (struct gpu_hdr *)gpu_req;
    h->type = type; h->flags = 0; h->fence = 0; h->ctx = 0; h->pad = 0;
    gpu_q.desc[0].addr = (unsigned long)gpu_req;
    gpu_q.desc[0].len = 24 + req_extra;
    gpu_q.desc[0].flags = 1; /* NEXT */
    gpu_q.desc[0].next = 1;
    gpu_q.desc[1].addr = (unsigned long)gpu_resp;
    gpu_q.desc[1].len = resp_len;
    gpu_q.desc[1].flags = 2; /* WRITE */
    gpu_q.desc[1].next = 0;
    gpu_q.avail->ring[gpu_q.avail_idx % GPU_QN] = 0;
    __asm__ volatile("dmb sy" ::: "memory");
    gpu_q.avail_idx++;
    gpu_q.avail->idx = gpu_q.avail_idx;
    vq_kick(gpu_r, 0); /* controlq */
    long spin = 0;
    unsigned int id, len;
    for (;;) {
        if (vq_poll_used(&gpu_q, &id, &len)) break;
        if (++spin > 500000000L) return -1; /* device not answering */
    }
    vmmio_ack_irq(gpu_r);
    return (int)((struct gpu_hdr *)gpu_resp)->type;
}

static int gpu_init_one(volatile unsigned int *r) {
    gpu_r = r;
    int version = vmmio_init(r, 0, 1, 0);
    if (version < 0) { uart_puts("virtio-gpu: features rejected\n"); return -1; }
    if (vq_setup(r, version, 0, GPU_QN, gpu_qmem, &gpu_q) != 0) {
        uart_puts("virtio-gpu: no control queue\n");
        return -1;
    }
    r[0x70 / 4] |= 4; /* DRIVER_OK */
    int t = gpu_cmd(GPU_CMD_GET_DISPLAY_INFO, 0, 24 + 16 * 24);
    if (t != GPU_RESP_OK_DISPLAY_INFO) { uart_puts("virtio-gpu: no display info\n"); return -1; }
    uart_puts("virtio-gpu: scanout ");
    uart_putnum(gpu_resp32(24 + 8)); /* pmodes[0].r.width */
    uart_putc('x');
    uart_putnum(gpu_resp32(24 + 12)); /* pmodes[0].r.height */
    uart_puts(gpu_resp32(24 + 16) ? " enabled\n" : " (reported disabled)\n");
    /* RESOURCE_CREATE_2D: resource_id, format, width, height */
    gpu_put32(24, 1); gpu_put32(28, GPU_FORMAT_B8G8R8X8);
    gpu_put32(32, FB_W); gpu_put32(36, FB_H);
    t = gpu_cmd(GPU_CMD_RESOURCE_CREATE_2D, 16, 24);
    if (t != GPU_RESP_OK_NODATA) { uart_puts("virtio-gpu: create2d failed\n"); return -1; }
    /* RESOURCE_ATTACH_BACKING: resource_id, nr_entries, {addr, len, pad} */
    gpu_put32(24, 1); gpu_put32(28, 1);
    gpu_put64(32, (unsigned long)fb);
    gpu_put32(40, FB_W * FB_H * 4); gpu_put32(44, 0);
    t = gpu_cmd(GPU_CMD_RESOURCE_ATTACH_BACKING, 24, 24);
    if (t != GPU_RESP_OK_NODATA) { uart_puts("virtio-gpu: attach backing failed\n"); return -1; }
    /* SET_SCANOUT: rect, scanout_id, resource_id */
    gpu_put32(24, 0); gpu_put32(28, 0); gpu_put32(32, FB_W); gpu_put32(36, FB_H);
    gpu_put32(40, 0); gpu_put32(44, 1);
    t = gpu_cmd(GPU_CMD_SET_SCANOUT, 24, 24);
    if (t != GPU_RESP_OK_NODATA) { uart_puts("virtio-gpu: set scanout failed\n"); return -1; }
    gpu_active = 1;
    return 0;
}

static void gpu_flush(void) {
    if (!gpu_active) return;
    /* TRANSFER_TO_HOST_2D: rect, offset, resource_id, pad */
    gpu_put32(24, 0); gpu_put32(28, 0); gpu_put32(32, FB_W); gpu_put32(36, FB_H);
    gpu_put64(40, 0);
    gpu_put32(48, 1); gpu_put32(52, 0);
    gpu_cmd(GPU_CMD_TRANSFER_TO_HOST_2D, 32, 24);
    /* RESOURCE_FLUSH: rect, resource_id, pad */
    gpu_put32(24, 0); gpu_put32(28, 0); gpu_put32(32, FB_W); gpu_put32(36, FB_H);
    gpu_put32(40, 1); gpu_put32(44, 0);
    gpu_cmd(GPU_CMD_RESOURCE_FLUSH, 24, 24);
}

static void disp_flush(void) { if (gpu_active) gpu_flush(); }

/* Display selection: virtio-gpu first (what Vectras shows), ramfb fallback
   (the desktop-QEMU setup used through stage 8.1). */
static void display_init(void) {
    volatile unsigned int *gr = vmmio_find_n(16, 0); /* DeviceID: GPU */
    if (gr) {
        if (gpu_init_one(gr) == 0) {
            fb_ready = 1;
            display_name = "virtio-gpu";
            uart_puts("display: virtio-gpu\n");
            return;
        }
    }
    uart_puts("virtio-gpu: none\n");
    screen_init();
    if (fb_ready) {
        display_name = "ramfb";
        uart_puts("display: ramfb\n");
    } else {
        display_name = "none";
    }
}

/* --- milestone 8.7: virtio-blk + NEOFS persistent storage ---
   Disk layout (block = 4096 bytes = 8 sectors):
     block 0  superblock   block 1  block bitmap   block 2  root directory
     block 3+ file data, one contiguous extent per file (max 16 blocks)
   All on-disk fields are little-endian and serialized byte by byte: with
   the MMU off every access is Device-nGnRnE, so packed-struct casts of
   disk data would fault on unaligned fields. Formatting is explicit
   (the mkfs command) - a blank disk boots into the RAM fallback with a
   log line saying so, never into a surprise format. */
#define BLK_QN 16
#define BLK_F_RO (1u << 5)
#define BLK_F_FLUSH (1u << 9)
#define NEOFS_BLOCK 4096u
#define NEOFS_MAX_BLOCKS 32768u /* one bitmap block covers 128MB */
static volatile unsigned int *blk_r = 0;
static struct vq blk_q;
static unsigned char blk_qmem[8192] __attribute__((aligned(4096)));
static unsigned long long blk_capacity_sectors = 0;
static int blk_ro = 0, blk_flush_ok = 0;
static unsigned char blk_hdr[16] __attribute__((aligned(16)));
static unsigned char blk_status = 0xFF;
static unsigned char blk_buf[NEOFS_BLOCK] __attribute__((aligned(4096)));

static int blk_present(void) { return blk_r != 0; }
static unsigned long blk_capacity_mb(void) {
    return (unsigned long)(blk_capacity_sectors / 2048);
}

/* One synchronous block request (4096 bytes) or a flush. Completion is
   polled with a tick timeout (~2s) plus a spin cap, in case ticks are
   not advancing yet. Returns 0 on device status OK. */
static int blk_request(unsigned int type, unsigned long long sector,
                       unsigned char *data, int data_write) {
    for (int i = 0; i < 16; i++) blk_hdr[i] = 0;
    blk_hdr[0] = (unsigned char)type; /* type u32 LE, reserved stays 0 */
    for (int i = 0; i < 8; i++)
        blk_hdr[8 + i] = (unsigned char)(sector >> (8 * i));
    blk_status = 0xFF;
    int nd = 0;
    blk_q.desc[nd].addr = (unsigned long)blk_hdr;
    blk_q.desc[nd].len = 16;
    blk_q.desc[nd].flags = 1; /* NEXT */
    blk_q.desc[nd].next = 1;
    nd++;
    if (data) {
        blk_q.desc[nd].addr = (unsigned long)data;
        blk_q.desc[nd].len = NEOFS_BLOCK;
        blk_q.desc[nd].flags = (unsigned short)(1 | (data_write ? 0 : 2));
        blk_q.desc[nd].next = 2;
        nd++;
    }
    blk_q.desc[nd].addr = (unsigned long)&blk_status;
    blk_q.desc[nd].len = 1;
    blk_q.desc[nd].flags = 2; /* WRITE */
    blk_q.desc[nd].next = 0;
    blk_q.avail->ring[blk_q.avail_idx % BLK_QN] = 0;
    __asm__ volatile("dmb sy" ::: "memory");
    blk_q.avail_idx++;
    blk_q.avail->idx = blk_q.avail_idx;
    vq_kick(blk_r, 0);
    unsigned long deadline = ticks + 2 * TICK_HZ;
    long spin = 0;
    unsigned int id, len;
    for (;;) {
        if (vq_poll_used(&blk_q, &id, &len)) break;
        if (ticks > deadline || ++spin > 500000000L) return -1;
    }
    vmmio_ack_irq(blk_r);
    return blk_status == 0 ? 0 : -1;
}
static int blk_read_block(unsigned int block, unsigned char *buf) {
    if (!blk_r || (unsigned long long)(block + 1) * 8 > blk_capacity_sectors)
        return -1;
    return blk_request(0, (unsigned long long)block * 8, buf, 0); /* IN */
}
static int blk_write_block(unsigned int block, unsigned char *buf) {
    if (!blk_r || blk_ro ||
        (unsigned long long)(block + 1) * 8 > blk_capacity_sectors)
        return -1;
    return blk_request(1, (unsigned long long)block * 8, buf, 1); /* OUT */
}
static int blk_flush(void) {
    if (!blk_r) return -1;
    if (!blk_flush_ok) return 0; /* logged at init: weaker guarantee */
    return blk_request(4, 0, 0, 0); /* FLUSH */
}

static void blk_init(void) {
    volatile unsigned int *r = vmmio_find_n(2, 0); /* DeviceID: block */
    if (!r) {
        uart_puts("virtio-blk: none\n");
        return;
    }
    unsigned int got = 0;
    int version = vmmio_init(r, BLK_F_FLUSH, 1, &got);
    if (version < 0) {
        uart_puts("virtio-blk: features rejected\n");
        return;
    }
    blk_r = r;
    blk_ro = (got & BLK_F_RO) != 0;
    /* RO is a device property, not a feature to accept: re-read offered. */
    r[0x14 / 4] = 0;
    blk_ro = (r[0x10 / 4] & BLK_F_RO) != 0;
    blk_flush_ok = (got & BLK_F_FLUSH) != 0;
    if (vq_setup(r, version, 0, BLK_QN, blk_qmem, &blk_q) != 0) {
        uart_puts("virtio-blk: no queue\n");
        blk_r = 0;
        return;
    }
    r[0x70 / 4] |= 4; /* DRIVER_OK */
    /* capacity: u64 in 512-byte sectors at config offset 0, read as two
       aligned 32-bit halves. */
    unsigned int lo = *(volatile unsigned int *)((unsigned long)r + 0x100);
    unsigned int hi = *(volatile unsigned int *)((unsigned long)r + 0x104);
    blk_capacity_sectors = ((unsigned long long)hi << 32) | lo;
    uart_puts("virtio-blk: ");
    uart_putnum(blk_capacity_mb());
    uart_puts(" MB");
    if (blk_ro) uart_puts(" read-only");
    if (!blk_flush_ok) uart_puts(" (no FLUSH: persistence not guaranteed)");
    uart_puts("\n");
}

/* --- NEOFS --- */
struct neofs_dirent {
    int used;
    char name[FS_NAME_MAX];
    unsigned int size, start, count, generation, checksum;
};
static struct neofs_dirent neofs_dir[FS_MAX_FILES];
static unsigned char neofs_bitmap[NEOFS_BLOCK];
static unsigned int neofs_total_blocks = 0;
static unsigned int neofs_generation = 0;

static void put32(unsigned char *b, unsigned int off, unsigned int v) {
    for (int i = 0; i < 4; i++) b[off + i] = (unsigned char)(v >> (8 * i));
}
static unsigned int get32(const unsigned char *b, unsigned int off) {
    unsigned int v = 0;
    for (int i = 3; i >= 0; i--) v = (v << 8) | b[off + i];
    return v;
}
static unsigned int fnv1a(const unsigned char *b, unsigned long n) {
    unsigned int h = 2166136261u;
    for (unsigned long i = 0; i < n; i++) {
        h ^= b[i];
        h *= 16777619u;
    }
    return h;
}
static int neofs_bit(unsigned int block) {
    return (neofs_bitmap[block / 8] >> (block % 8)) & 1;
}
static void neofs_set_bit(unsigned int block, int v) {
    if (v) neofs_bitmap[block / 8] |= (unsigned char)(1u << (block % 8));
    else neofs_bitmap[block / 8] &= (unsigned char)~(1u << (block % 8));
}
static int neofs_sync_bitmap(void) {
    if (blk_write_block(1, neofs_bitmap) != 0) return -1;
    return blk_flush();
}
static int neofs_sync_dir(void) {
    for (int i = 0; i < (int)NEOFS_BLOCK; i++) blk_buf[i] = 0;
    for (int i = 0; i < FS_MAX_FILES; i++) {
        unsigned char *e = blk_buf + i * 128;
        struct neofs_dirent *d = &neofs_dir[i];
        e[0] = d->used ? 1 : 0;
        for (int j = 0; j < FS_NAME_MAX && d->name[j]; j++) e[1 + j] = (unsigned char)d->name[j];
        put32(e, 29, d->size);
        put32(e, 33, d->start);
        put32(e, 37, d->count);
        put32(e, 41, d->generation);
        put32(e, 45, d->checksum);
    }
    if (blk_write_block(2, blk_buf) != 0) return -1;
    return blk_flush();
}
static int neofs_write_super(void) {
    for (int i = 0; i < (int)NEOFS_BLOCK; i++) blk_buf[i] = 0;
    const char *magic = "NEOFS1";
    for (int i = 0; i < 6; i++) blk_buf[i] = (unsigned char)magic[i];
    put32(blk_buf, 8, 1);                 /* version */
    put32(blk_buf, 12, NEOFS_BLOCK);      /* block_size */
    put32(blk_buf, 16, neofs_total_blocks);
    put32(blk_buf, 20, 1);                /* bitmap_block */
    put32(blk_buf, 24, 2);                /* dir_block */
    put32(blk_buf, 28, neofs_generation);
    put32(blk_buf, 32, fnv1a(blk_buf, 32));
    if (blk_write_block(0, blk_buf) != 0) return -1;
    return blk_flush();
}

/* Mount if a valid NEOFS is present. Every failure path says why and
   leaves the RAM fallback in charge; nothing is formatted here. */
static int neofs_mount(void) {
    if (!blk_r) {
        uart_puts("neofs: no disk, RAM fs\n");
        return -1;
    }
    if (blk_read_block(0, blk_buf) != 0) {
        uart_puts("neofs: superblock read failed, RAM fs\n");
        return -1;
    }
    const char *magic = "NEOFS1";
    int magic_ok = 1;
    for (int i = 0; i < 6; i++) if (blk_buf[i] != (unsigned char)magic[i]) magic_ok = 0;
    if (!magic_ok || blk_buf[6] != 0 || blk_buf[7] != 0) {
        uart_puts("neofs: blank (no magic), RAM fs; 'mkfs' to format\n");
        return -1;
    }
    unsigned int version = get32(blk_buf, 8);
    unsigned int block_size = get32(blk_buf, 12);
    unsigned int total = get32(blk_buf, 16);
    unsigned int bitmap_block = get32(blk_buf, 20);
    unsigned int dir_block = get32(blk_buf, 24);
    unsigned int generation = get32(blk_buf, 28);
    unsigned int checksum = get32(blk_buf, 32);
    unsigned long long disk_blocks = blk_capacity_sectors / 8;
    if (version != 1 || block_size != NEOFS_BLOCK || bitmap_block != 1 ||
        dir_block != 2 || total < 3 || total > NEOFS_MAX_BLOCKS ||
        (unsigned long long)total > disk_blocks ||
        checksum != fnv1a(blk_buf, 32)) {
        uart_puts("neofs: corrupt (bad checksum/range), RAM fs\n");
        return -1;
    }
    if (blk_read_block(1, neofs_bitmap) != 0 ||
        blk_read_block(2, blk_buf) != 0) {
        uart_puts("neofs: metadata read failed, RAM fs\n");
        return -1;
    }
    for (int i = 0; i < FS_MAX_FILES; i++) {
        unsigned char *e = blk_buf + i * 128;
        struct neofs_dirent *d = &neofs_dir[i];
        d->used = e[0] ? 1 : 0;
        int j = 0;
        for (; j < FS_NAME_MAX - 1 && e[1 + j]; j++) d->name[j] = (char)e[1 + j];
        d->name[j] = 0;
        d->size = get32(e, 29);
        d->start = get32(e, 33);
        d->count = get32(e, 37);
        d->generation = get32(e, 41);
        d->checksum = get32(e, 45);
        if (!d->used) continue;
        unsigned int want = (d->size + NEOFS_BLOCK - 1) / NEOFS_BLOCK;
        if (!fs_name_ok(d->name) || d->size > FS_MAX_PAGES * NEOFS_BLOCK ||
            d->count != want || (want && (d->start < 3 ||
            d->start + d->count > total || d->start + d->count < d->start))) {
            uart_puts("neofs: corrupt (bad directory entry), RAM fs\n");
            return -1;
        }
    }
    neofs_total_blocks = total;
    neofs_generation = generation;
    fs_backend = FS_NEOFS;
    uart_puts("neofs: mounted ");
    uart_putnum(total * NEOFS_BLOCK / (1024 * 1024));
    uart_puts(" MB, ");
    uart_putnum((unsigned long)neofs_count());
    uart_puts(" files\n");
    return 0;
}

/* Explicit format only. Refuses when already mounted (the shell checks
   that too) so a stray mkfs cannot wipe a live filesystem. */
static int neofs_mkfs(void) {
    if (fs_backend == FS_NEOFS) return -2;
    if (!blk_r) return -1;
    if (blk_ro) return -3;
    unsigned long long disk_blocks = blk_capacity_sectors / 8;
    if (disk_blocks < 4) return -1;
    neofs_total_blocks = disk_blocks > NEOFS_MAX_BLOCKS
                             ? NEOFS_MAX_BLOCKS
                             : (unsigned int)disk_blocks;
    neofs_generation++;
    for (int i = 0; i < (int)NEOFS_BLOCK; i++) neofs_bitmap[i] = 0;
    neofs_set_bit(0, 1);
    neofs_set_bit(1, 1);
    neofs_set_bit(2, 1);
    for (int i = 0; i < FS_MAX_FILES; i++) {
        neofs_dir[i].used = 0;
        neofs_dir[i].name[0] = 0;
        neofs_dir[i].size = neofs_dir[i].start = neofs_dir[i].count = 0;
        neofs_dir[i].generation = neofs_dir[i].checksum = 0;
    }
    /* Directory and bitmap first, superblock last: a crash mid-format
       leaves a disk that still does not mount, not a half-valid one. */
    if (neofs_sync_dir() != 0) return -1;
    if (neofs_sync_bitmap() != 0) return -1;
    if (neofs_write_super() != 0) return -1;
    fs_backend = FS_NEOFS;
    uart_puts("neofs: formatted ");
    uart_putnum(neofs_total_blocks * NEOFS_BLOCK / (1024 * 1024));
    uart_puts(" MB\n");
    return 0;
}

static int neofs_find(const char *name) {
    if (!name[0]) return -1;
    for (int i = 0; i < FS_MAX_FILES; i++)
        if (neofs_dir[i].used && streq(neofs_dir[i].name, name)) return i;
    return -1;
}
static int neofs_count(void) {
    int n = 0;
    for (int i = 0; i < FS_MAX_FILES; i++) if (neofs_dir[i].used) n++;
    return n;
}
static int neofs_entry(int idx, char *name, unsigned long *size) {
    if (idx < 0 || idx >= FS_MAX_FILES || !neofs_dir[idx].used) return 0;
    int j = 0;
    for (; j < FS_NAME_MAX - 1 && neofs_dir[idx].name[j]; j++)
        name[j] = neofs_dir[idx].name[j];
    name[j] = 0;
    *size = neofs_dir[idx].size;
    return 1;
}
static int neofs_read(int idx, unsigned long off, char *buf, unsigned long len) {
    if (idx < 0 || idx >= FS_MAX_FILES || !neofs_dir[idx].used) return -1;
    struct neofs_dirent *d = &neofs_dir[idx];
    if (off >= d->size) return 0;
    if (len > d->size - off) len = d->size - off;
    unsigned long done = 0;
    while (done < len) {
        unsigned long o = off + done;
        unsigned int block = d->start + (unsigned int)(o / NEOFS_BLOCK);
        unsigned int within = (unsigned int)(o % NEOFS_BLOCK);
        if (blk_read_block(block, blk_buf) != 0) return -1;
        unsigned long chunk = NEOFS_BLOCK - within;
        if (chunk > len - done) chunk = len - done;
        for (unsigned long i = 0; i < chunk; i++) buf[done + i] = (char)blk_buf[within + i];
        done += chunk;
    }
    return (int)len;
}
static int neofs_alloc_blocks(unsigned int n) {
    if (n == 0) return 0;
    unsigned int run = 0, run_start = 0;
    for (unsigned int b = 3; b < neofs_total_blocks; b++) {
        if (!neofs_bit(b)) {
            if (run == 0) run_start = b;
            if (++run == n) {
                for (unsigned int i = 0; i < n; i++) neofs_set_bit(run_start + i, 1);
                return (int)run_start;
            }
        } else {
            run = 0;
        }
    }
    return -1;
}
static void neofs_free_blocks(unsigned int start, unsigned int n) {
    for (unsigned int i = 0; i < n; i++) neofs_set_bit(start + i, 0);
}
/* Commit order, so a crash always leaves either the old file or the new
   one, never a directory pointing at unwritten data:
     data blocks -> flush -> bitmap (new extent marked) -> flush ->
     directory (new entry visible) -> flush -> free old -> bitmap -> flush.
   Marking the bitmap before the directory matters: the other order can
   leave a live file whose blocks look free after a crash. */
static int neofs_write_all(const char *name, const char *data, unsigned long len) {
    if (blk_ro) return -1;
    int idx = neofs_find(name);
    int is_new = idx < 0;
    if (is_new) {
        for (int i = 0; i < FS_MAX_FILES; i++)
            if (!neofs_dir[i].used) { idx = i; break; }
        if (idx < 0) return -1;
    }
    unsigned int count = (unsigned int)((len + NEOFS_BLOCK - 1) / NEOFS_BLOCK);
    int start = neofs_alloc_blocks(count);
    if (count && start < 0) return -1;
    for (unsigned int b = 0; b < count; b++) {
        for (int i = 0; i < (int)NEOFS_BLOCK; i++) blk_buf[i] = 0;
        unsigned long base = (unsigned long)b * NEOFS_BLOCK;
        unsigned long chunk = len - base;
        if (chunk > NEOFS_BLOCK) chunk = NEOFS_BLOCK;
        for (unsigned long i = 0; i < chunk; i++) blk_buf[i] = (unsigned char)data[base + i];
        if (blk_write_block((unsigned int)start + b, blk_buf) != 0) return -1;
    }
    if (blk_flush() != 0) return -1;
    if (neofs_sync_bitmap() != 0) return -1;
    struct neofs_dirent old = neofs_dir[idx];
    struct neofs_dirent *d = &neofs_dir[idx];
    d->used = 1;
    int j = 0;
    for (; j < FS_NAME_MAX - 1 && name[j]; j++) d->name[j] = name[j];
    d->name[j] = 0;
    d->size = (unsigned int)len;
    d->start = count ? (unsigned int)start : 0;
    d->count = count;
    d->generation = old.generation + 1;
    d->checksum = fnv1a((const unsigned char *)data, len);
    if (neofs_sync_dir() != 0) { neofs_dir[idx] = old; return -1; }
    if (!is_new && old.count) {
        neofs_free_blocks(old.start, old.count);
        if (neofs_sync_bitmap() != 0) return -1;
    }
    return 0;
}
static int neofs_delete(int idx) {
    if (blk_ro) return -1;
    if (idx < 0 || idx >= FS_MAX_FILES || !neofs_dir[idx].used) return -1;
    struct neofs_dirent old = neofs_dir[idx];
    neofs_dir[idx].used = 0;
    neofs_dir[idx].size = 0;
    neofs_dir[idx].count = 0;
    if (neofs_sync_dir() != 0) { neofs_dir[idx] = old; return -1; }
    if (old.count) {
        neofs_free_blocks(old.start, old.count);
        if (neofs_sync_bitmap() != 0) return -1;
    }
    return 0;
}

/* --- GUI main loop --- */
static void gui_main(void) {
    vi_init();
    wm_init();
    term_clear();
    term_puts("NeoOS " NEOOS_VERSION " terminal. Type 'help'.\n");
    term_puts("neo> ");
    gui_dirty = 1;
    unsigned long last_second = uptime_seconds();
    uart_puts("gui on (UART ESC returns to serial shell)\n");
    while (1) {
        for (int i = 0; i < vi_count; i++) vi_poll(&vi_devs[i]);
        for (;;) {
            int k = uart_trygetc();       /* RXFE clear: byte waiting */
            if (k < 0) break;
            if (k == 0x1B) { uart_puts("\ngui off\n"); return; }
            inq_push(k == '\r' ? '\n' : (char)k);
        }
        int c;
        /* Serial keys go to the terminal even when another window has focus:
           the serial console has no pointer, so dropping them looked broken. */
        while ((c = inq_pop()) >= 0) term_key((char)c);
        /* The clock only needs a repaint when the second changes; repainting on
           every 100ms tick would cost a full framebuffer redraw 10x a second. */
        if (uptime_seconds() != last_second) { last_second = uptime_seconds(); gui_dirty = 1; }
        if (gui_dirty) { wm_redraw(); disp_flush(); gui_dirty = 0; }
    }
}

/* ---------- main ---------- */
void kernel_main(void) {
    uart_puts("NeoOS " NEOOS_VERSION " kernel: boot ok (" NEOOS_ARCH ")\n");
    irq_init();
    uart_puts("timer on\n");
    mem_init();
    mem_selftest();
    sched_init();
    blk_init();
    if (neofs_mount() != 0) fs_seed_all(); /* RAM fallback only */
    display_init();
    if (fb_ready) gui_main(); /* returns when UART ESC is pressed */
    draw_scene();
    shell();
}
