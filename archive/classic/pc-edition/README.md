# NeoOS PC Edition

NeoOS PC Edition is the real-hardware Linux distribution track of NeoOS. It is built with Debian Live and KDE Plasma, with an optional Debian Installer entry in the boot menu.

## Debian releases

The build supports **Debian 10 (Buster), Debian 11 (Bullseye), and Debian 12 (Bookworm)**. Debian 12 is the default. Select a release from the GitHub Actions workflow-dispatch menu or set `DEBIAN_VERSION=10`, `11`, or `12` when running the build script.

- Debian 12 uses the current Debian mirrors and the `non-free-firmware` component.
- Debian 10 and 11 use Debian archive mirrors because these releases are no longer in regular security support. They are for compatibility/testing, not recommended for an internet-connected daily-use installation.
- The generated ISO is experimental. Test it in a virtual machine first and verify the SHA-256 checksum before using it on a real PC.

## Build

Run the build script as root inside a Debian 12 build container (the GitHub Actions workflow does this automatically):

    DEBIAN_VERSION=12 bash os/build.sh

Change `12` to `10` or `11` to target an older release. The resulting ISO and checksum are written to `out/`.

GitHub Actions builds the ISO when PC Edition source files change. Successful main-branch builds publish a prerelease with the ISO and SHA-256 checksum; CI builds are available as downloadable workflow artifacts.

## Boot and install choices

The image uses Debian Live boot tooling and requests a Debian Installer entry in the boot menu. Available menu entries depend on the selected Debian release and live-build output. Choose the live system to try NeoOS without installing, or the installer entry to install to disk. Always review the target disk and partition choices carefully; installation can erase existing data.

## Welcome screen

After the KDE desktop starts, a Windows-inspired welcome window says **“안녕하세요! 컴퓨터가 부팅 중입니다.”** and offers:

- **NeoOS 시작하기** — close the welcome window and use the desktop.
- **양양 AI 열기** — launch the desktop AI chat with multiple provider/model choices.
- **컴퓨터 정보 보기** — inspect CPU, GPU, memory, storage and kernel details.
- **NeoOS 설치 안내** — explain how to select the installer from the boot menu.
- **다시 시작 / 종료** — request a system reboot or shutdown.

The welcome window does not automatically repartition or install to a disk.

## Included desktop apps

The KDE desktop includes Firefox ESR, Konsole, Dolphin, Kate, NetworkManager, Python/Tk, hardware inspection utilities and YangYang AI.

The YangYang AI desktop app supports Local Ollama, OpenRouter, Google Gemini, Groq, DeepSeek, Qwen/Alibaba Cloud, Z.ai/GLM, Mistral AI, and Hugging Face. API keys remain in process memory and cloud requests require a per-session consent checkbox. Provider availability, model IDs, quotas, and charges depend on the provider account. Local Ollama and its model weights are not bundled.

## Hardware

After booting the live system:

    neoos-hardware

This reports CPU, PCI GPU, memory, storage, kernel and available OpenGL renderer information. Graphics acceleration and firmware availability depend on the device and the selected Debian release.

## Status and limits

This is an experimental live ISO, not a guarantee of Windows-style hardware compatibility or a tested production installer. The workflow build must complete, and the resulting ISO should be booted in a VM before it is described as verified. Debian 10 and 11 are archived releases; prefer Debian 12 for testing and normal use.
