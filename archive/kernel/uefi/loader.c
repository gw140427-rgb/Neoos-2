// NeoOS UEFI loader: loads kernel.elf from the ESP, copies its PT_LOAD
// segments to their physical addresses, exits boot services, turns the
// MMU off, and jumps to the kernel entry. Built with gnu-efi.
#include <efi.h>
#include <efilib.h>

// Minimal ELF64 structures (avoid host <elf.h> quirks under gnu-efi flags).
struct elf64_ehdr {
    UINT8 e_ident[16];
    UINT16 e_type, e_machine;
    UINT32 e_version;
    UINT64 e_entry, e_phoff, e_shoff;
    UINT32 e_flags;
    UINT16 e_ehsize, e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx;
};
struct elf64_phdr {
    UINT32 p_type, p_flags;
    UINT64 p_offset, p_vaddr, p_paddr, p_filesz, p_memsz, p_align;
};

EFI_STATUS EFIAPI efi_main(EFI_HANDLE ImageHandle, EFI_SYSTEM_TABLE *SystemTable) {
    InitializeLib(ImageHandle, SystemTable);

    EFI_STATUS status;
    EFI_LOADED_IMAGE *loaded = NULL;
    status = BS->OpenProtocol(ImageHandle, &gEfiLoadedImageProtocolGuid,
                              (VOID **)&loaded, ImageHandle, NULL,
                              EFI_OPEN_PROTOCOL_GET_PROTOCOL);
    if (EFI_ERROR(status)) { Print(L"loader: no LoadedImage\r\n"); return status; }

    EFI_FILE_IO_INTERFACE *fs = NULL;
    status = BS->OpenProtocol(loaded->DeviceHandle, &gEfiSimpleFileSystemProtocolGuid,
                              (VOID **)&fs, ImageHandle, NULL,
                              EFI_OPEN_PROTOCOL_GET_PROTOCOL);
    if (EFI_ERROR(status)) { Print(L"loader: no SimpleFileSystem\r\n"); return status; }

    EFI_FILE_HANDLE root = NULL;
    status = fs->OpenVolume(fs, &root);
    if (EFI_ERROR(status)) { Print(L"loader: OpenVolume failed\r\n"); return status; }

    EFI_FILE_HANDLE file = NULL;
    status = root->Open(root, &file, L"\\kernel.elf", EFI_FILE_MODE_READ, 0);
    if (EFI_ERROR(status)) { Print(L"loader: kernel.elf not found\r\n"); return status; }

    // File size via GetInfo.
    UINT8 info_buf[256];
    UINTN info_size = sizeof(info_buf);
    status = file->GetInfo(file, &gEfiFileInfoGuid, &info_size, info_buf);
    if (EFI_ERROR(status)) { Print(L"loader: GetInfo failed\r\n"); return status; }
    EFI_FILE_INFO *info = (EFI_FILE_INFO *)info_buf;
    UINTN file_size = (UINTN)info->FileSize;

    UINT8 *buf = AllocatePool(file_size);
    if (!buf) { Print(L"loader: AllocatePool failed\r\n"); return EFI_OUT_OF_RESOURCES; }
    UINTN read_size = file_size;
    status = file->Read(file, &read_size, buf);
    if (EFI_ERROR(status) || read_size != file_size) {
        Print(L"loader: Read failed (%d of %d bytes)\r\n", (UINT64)read_size, (UINT64)file_size);
        return EFI_ERROR(status) ? status : EFI_LOAD_ERROR;   /* short read is an error too */
    }
    file->Close(file);

    struct elf64_ehdr *eh = (struct elf64_ehdr *)buf;
    if (eh->e_ident[0] != 0x7F || eh->e_ident[1] != 'E' || eh->e_ident[2] != 'L' ||
        eh->e_ident[3] != 'F' || eh->e_machine != 0xB7) {
        Print(L"loader: not an AArch64 ELF\r\n");
        return EFI_LOAD_ERROR;
    }
    // Bound the program header table against the file we actually read, so a
    // truncated or corrupt kernel.elf cannot make the loader read past its buffer.
    if (eh->e_phentsize != sizeof(struct elf64_phdr) ||
        eh->e_phoff > file_size ||
        (UINT64)eh->e_phnum * sizeof(struct elf64_phdr) > file_size - eh->e_phoff) {
        Print(L"loader: bad program header table\r\n");
        return EFI_LOAD_ERROR;
    }
    Print(L"loader: kernel.elf %d bytes, entry %lx\r\n", (UINT64)file_size, eh->e_entry);

    for (int i = 0; i < eh->e_phnum; i++) {
        struct elf64_phdr *ph = (struct elf64_phdr *)(buf + eh->e_phoff + i * eh->e_phentsize);
        if (ph->p_type != 1) continue; // PT_LOAD
        if (ph->p_offset > file_size || ph->p_filesz > file_size - ph->p_offset) {
            Print(L"loader: segment outside the file\r\n");
            return EFI_LOAD_ERROR;
        }
        UINT8 *dest = (UINT8 *)(UINTN)ph->p_paddr;
        UINT8 *src = buf + ph->p_offset;
        for (UINT64 j = 0; j < ph->p_filesz; j++) dest[j] = src[j];
        for (UINT64 j = ph->p_filesz; j < ph->p_memsz; j++) dest[j] = 0;
    }
    UINT64 entry = eh->e_entry;
    FreePool(buf);

    // ExitBootServices: get the memory map, then exit (retry once on map change).
    UINTN map_size = 0, map_key = 0, desc_size = 0;
    UINT32 desc_ver = 0;
    BS->GetMemoryMap(&map_size, NULL, &map_key, &desc_size, &desc_ver);
    map_size += 8 * desc_size;
    EFI_MEMORY_DESCRIPTOR *map = AllocatePool(map_size);
    status = BS->GetMemoryMap(&map_size, map, &map_key, &desc_size, &desc_ver);
    if (EFI_ERROR(status)) { Print(L"loader: GetMemoryMap failed\r\n"); return status; }
    status = BS->ExitBootServices(ImageHandle, map_key);
    if (EFI_ERROR(status)) {
        BS->GetMemoryMap(&map_size, map, &map_key, &desc_size, &desc_ver);
        status = BS->ExitBootServices(ImageHandle, map_key);
        if (EFI_ERROR(status)) return status;
    }

    // Firmware ran with the MMU on (identity-mapped on QEMU virt): turn it
    // off so the kernel sees the same bare environment as QEMU -kernel boot.
    // The handoff level matters: EDK2 runs at EL2 when the machine exposes
    // EL2 (QEMU virt,virtualization=on; Vectras's ARM64 VM), and then the
    // ACTIVE translation regime is EL2's. The old code only cleared
    // SCTLR_EL1, leaving the EL2 MMU on with firmware page tables, and the
    // kernel faulted on its first instruction. Clear SCTLR at the level we
    // are actually running at. (The kernel's boot stub also normalizes the
    // exception level itself; this keeps the loader's promise true too.)
    __asm__ volatile(
        "mrs x0, CurrentEL\n"
        "lsr x0, x0, #2\n"
        "and x0, x0, #3\n"
        "cmp x0, #2\n"
        "b.eq 2f\n"
        "mrs x0, sctlr_el1\n"
        "bic x0, x0, #1\n"
        "bic x0, x0, #4\n"
        "bic x0, x0, #0x1000\n"
        "msr sctlr_el1, x0\n"
        "tlbi vmalle1\n"
        "b 3f\n"
        "2:\n"
        "mrs x0, sctlr_el2\n"
        "bic x0, x0, #1\n"
        "bic x0, x0, #4\n"
        "bic x0, x0, #0x1000\n"
        "msr sctlr_el2, x0\n"
        "tlbi alle2\n"
        "3:\n"
        "dsb sy\n"
        "isb\n"
        ::: "x0", "memory");

    ((void (*)(void))(UINTN)entry)();
    return EFI_SUCCESS; // never reached
}
