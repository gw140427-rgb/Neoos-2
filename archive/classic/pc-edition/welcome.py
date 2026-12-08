#!/usr/bin/env python3
"""NeoOS first-login welcome wizard for the Debian PC Edition."""
import subprocess
import tkinter as tk
from tkinter import messagebox, ttk
from pathlib import Path

RELEASE_FILE = Path("/etc/neoos-release")


def read_release():
    values = {}
    try:
        for line in RELEASE_FILE.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"')
    except OSError:
        pass
    return values


class WelcomeApp:
    def __init__(self, root):
        self.root = root
        version = read_release().get("DEBIAN_VERSION", "12")
        self.root.title("NeoOS PC Edition - 환영합니다")
        self.root.geometry("760x520")
        self.root.minsize(680, 480)
        self.root.configure(bg="#f3f6fb")
        shell = tk.Frame(root, bg="#f3f6fb", padx=38, pady=28)
        shell.pack(fill="both", expand=True)
        tk.Label(shell, text="안녕하세요! 컴퓨터가 부팅 중입니다.",
                 font=("Noto Sans CJK KR", 23, "bold"), fg="#15233b", bg="#f3f6fb").pack(anchor="w", pady=(8, 8))
        tk.Label(shell, text="NeoOS PC Edition에 오신 것을 환영합니다.",
                 font=("Noto Sans CJK KR", 13), fg="#42526b", bg="#f3f6fb").pack(anchor="w", pady=(0, 5))
        tk.Label(shell, text="Debian 기반 시스템 · Debian " + version,
                 font=("Noto Sans CJK KR", 10), fg="#61708a", bg="#f3f6fb").pack(anchor="w", pady=(0, 20))
        choices = tk.Frame(shell, bg="#f3f6fb")
        choices.pack(fill="x", pady=(0, 18))
        self._choice(choices, "NeoOS 시작하기", "데스크톱으로 이동합니다.", self.close)
        self._choice(choices, "양양 AI 열기", "다른 회사의 AI 모델을 선택해 대화합니다.", self.open_ai)
        self._choice(choices, "컴퓨터 정보 보기", "CPU, 그래픽, 메모리와 저장 장치를 확인합니다.", self.hardware)
        self._choice(choices, "NeoOS 설치 안내", "USB로 부팅했다면 부팅 메뉴의 Install 항목을 선택합니다.", self.install_help)
        tk.Label(shell, text="설치할 디스크를 선택할 때는 기존 파일이 지워질 수 있으니 주의하세요.",
                 font=("Noto Sans CJK KR", 9), fg="#7a3d20", bg="#f3f6fb",
                 wraplength=660, justify="left").pack(anchor="w", pady=(4, 14))
        bottom = tk.Frame(shell, bg="#f3f6fb")
        bottom.pack(fill="x", side="bottom")
        ttk.Button(bottom, text="다시 시작", command=self.reboot).pack(side="right", padx=(8, 0))
        ttk.Button(bottom, text="종료", command=self.shutdown).pack(side="right")

    def _choice(self, parent, title, description, command):
        card = tk.Frame(parent, bg="white", padx=14, pady=9, highlightthickness=1, highlightbackground="#d9e1ee")
        card.pack(fill="x", pady=4)
        ttk.Button(card, text=title, command=command, width=20).pack(side="left", padx=(0, 14))
        tk.Label(card, text=description, bg="white", fg="#42526b",
                 font=("Noto Sans CJK KR", 10), anchor="w").pack(side="left", fill="x", expand=True)

    def close(self):
        self.root.destroy()

    def open_ai(self):
        try:
            subprocess.Popen(["/usr/local/bin/yangyang-ai"])
        except OSError as exc:
            messagebox.showerror("양양 AI", "양양 AI를 실행할 수 없습니다.\n" + str(exc))

    def hardware(self):
        try:
            result = subprocess.run(["/usr/local/bin/neoos-hardware"], text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    timeout=15, check=False)
            dialog = tk.Toplevel(self.root)
            dialog.title("컴퓨터 정보")
            dialog.geometry("700x480")
            output = tk.Text(dialog, wrap="none", font=("monospace", 10))
            output.pack(fill="both", expand=True)
            output.insert("1.0", result.stdout or "정보를 가져오지 못했습니다.")
            output.configure(state="disabled")
        except (OSError, subprocess.SubprocessError) as exc:
            messagebox.showerror("컴퓨터 정보", str(exc))

    def install_help(self):
        messagebox.showinfo("NeoOS 설치 안내",
            "USB로 부팅한 경우 부팅 메뉴에서 Install NeoOS / Debian Installer 항목을 선택하세요.\n\n"
            "설치 프로그램에서 디스크와 파티션을 신중하게 확인하세요. 잘못된 선택은 기존 데이터를 삭제할 수 있습니다.\n"
            "이 환영 화면은 실행 중인 시스템을 자동으로 설치하거나 디스크를 변경하지 않습니다.")

    def reboot(self):
        if messagebox.askyesno("다시 시작", "컴퓨터를 다시 시작할까요?"):
            subprocess.Popen(["systemctl", "reboot"])

    def shutdown(self):
        if messagebox.askyesno("종료", "컴퓨터를 종료할까요?"):
            subprocess.Popen(["systemctl", "poweroff"])


def main():
    root = tk.Tk()
    WelcomeApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
