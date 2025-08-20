import os
import threading
import queue
import time
import requests
import json
import sys

# GUI
import customtkinter as ctk
from tkinter import messagebox, StringVar, BooleanVar

APP_TITLE = "GitHub Repo Auto Deleter"
CONFIG_FILE = "config_github_deleter.json"
GITHUB_API = "https://api.github.com"

# ---------------------- Util ----------------------


def load_config():
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_config(data: dict):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception:
        pass


def auth_headers(token: str):
    return {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "github-auto-deleter"
    }


def parse_link_header(link_header: str):
    links = {}
    if not link_header:
        return links
    parts = link_header.split(",")
    for p in parts:
        section = p.split(";")
        if len(section) < 2:
            continue
        url = section[0].strip()[1:-1]
        rel = section[1].strip().split("=")[1].strip('"')
        links[rel] = url
    return links

# ---------------------- API ----------------------


class GitHubClient:
    def __init__(self, token: str):
        self.token = token.strip()

    def get_user(self):
        r = requests.get(f"{GITHUB_API}/user",
                         headers=auth_headers(self.token), timeout=30)
        r.raise_for_status()
        return r.json()

    def list_repos_paged(self, visibility="all", affiliation="owner", per_page=100):
        url = f"{GITHUB_API}/user/repos?per_page={per_page}&visibility={visibility}&affiliation={affiliation}&sort=full_name&direction=asc"
        all_repos = []
        while url:
            r = requests.get(url, headers=auth_headers(self.token), timeout=60)
            r.raise_for_status()
            batch = r.json()
            all_repos.extend(batch)
            links = parse_link_header(r.headers.get("Link", ""))
            url = links.get("next")
        return all_repos

    def delete_repo(self, owner: str, repo: str):
        r = requests.delete(f"{GITHUB_API}/repos/{owner}/{repo}",
                            headers=auth_headers(self.token), timeout=60)
        if r.status_code == 204:
            return True, None
        else:
            try:
                err = r.json()
            except Exception:
                err = {"message": r.text}
            return False, err

# ---------------------- GUI App ----------------------


class GitHubDeleterApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")
        self.title(APP_TITLE)
        self.geometry("1080x720")
        self.minsize(980, 620)

        self.cfg = load_config()

        # State
        self.client = None
        self.username_var = StringVar(value="")
        self.token_var = StringVar(value=self.cfg.get("token", ""))
        self.filter_var = StringVar(value="")
        self.include_private = BooleanVar(value=True)
        self.include_public = BooleanVar(value=True)
        self.dry_run = BooleanVar(value=False)
        self.simpan_token = BooleanVar(value=bool(self.cfg.get("token")))
        self.repo_items = []
        self.repo_vars = []

        self.log_q = queue.Queue()
        self.running_threads = []

        self._build_ui()
        self._start_log_pump()

    # ---------- UI ----------
    def _build_ui(self):
        # Top frame
        top = ctk.CTkFrame(self, corner_radius=12, border_width=1)
        top.pack(fill="x", padx=16, pady=(16, 8))
        for i in range(5):
            top.grid_columnconfigure(i, weight=1)

        ctk.CTkLabel(top, text="GitHub Token:", wraplength=120).grid(
            row=0, column=0, sticky="w", padx=12, pady=(12, 4))
        token_entry = ctk.CTkEntry(top, textvariable=self.token_var, show="•")
        token_entry.grid(row=0, column=1, sticky="ew", padx=8, pady=(12, 4))

        self.show_token_var = BooleanVar(value=False)
        show_token_cb = ctk.CTkCheckBox(top, text="Tampilkan", variable=self.show_token_var,
                                        command=lambda: self._toggle_token_show(token_entry))
        show_token_cb.grid(row=0, column=2, sticky="w", padx=8, pady=(12, 4))

        simpan_cb = ctk.CTkCheckBox(
            top, text="Simpan token", variable=self.simpan_token)
        simpan_cb.grid(row=0, column=3, sticky="w", padx=8, pady=(12, 4))

        auth_btn = ctk.CTkButton(top, text="✔ Cek Akun", command=self._on_auth)
        auth_btn.grid(row=0, column=4, sticky="ew", padx=12, pady=(12, 4))

        ctk.CTkLabel(top, text="Akun:").grid(
            row=1, column=0, sticky="w", padx=12, pady=(0, 12))
        self.username_label = ctk.CTkLabel(top, textvariable=self.username_var,
                                           font=ctk.CTkFont(size=14, weight="bold"))
        self.username_label.grid(
            row=1, column=1, columnspan=4, sticky="w", padx=8, pady=(0, 12))

        # Mid controls
        mid = ctk.CTkFrame(self, corner_radius=12, border_width=1)
        mid.pack(fill="x", padx=16, pady=8)
        for i in range(8):
            mid.grid_columnconfigure(i, weight=1)

        ctk.CTkLabel(mid, text="Filter nama repo:").grid(
            row=0, column=0, sticky="w", padx=12, pady=12)
        filter_entry = ctk.CTkEntry(mid, textvariable=self.filter_var)
        filter_entry.grid(row=0, column=1, columnspan=3,
                          sticky="ew", padx=8, pady=12)
        filter_entry.bind("<KeyRelease>", lambda e: self._apply_filter())

        # Baris 2
        ctk.CTkCheckBox(mid, text="Public", variable=self.include_public,
                        command=self._apply_filter).grid(row=1, column=0, sticky="w", padx=12)
        ctk.CTkCheckBox(mid, text="Private", variable=self.include_private,
                        command=self._apply_filter).grid(row=1, column=1, sticky="w", padx=12)
        ctk.CTkCheckBox(mid, text="Dry Run (simulasi)", variable=self.dry_run).grid(
            row=1, column=2, sticky="w", padx=12)

        load_btn = ctk.CTkButton(
            mid, text="⟳ Muat Repo", command=self._on_load_repos)
        load_btn.grid(row=1, column=3, sticky="ew", padx=6, pady=6)

        select_all_btn = ctk.CTkButton(
            mid, text="☑ Pilih Semua", command=lambda: self._select_all(True))
        select_all_btn.grid(row=1, column=4, sticky="ew", padx=6, pady=6)

        clear_sel_btn = ctk.CTkButton(
            mid, text="☐ Bersihkan", command=lambda: self._select_all(False))
        clear_sel_btn.grid(row=1, column=5, sticky="ew", padx=6, pady=6)

        delete_btn = ctk.CTkButton(mid, fg_color="#B91C1C", hover_color="#991B1B",
                                   text="🗑 Hapus Dipilih", command=self._on_delete_selected)
        delete_btn.grid(row=1, column=6, columnspan=2,
                        sticky="ew", padx=6, pady=6)

        # Repo list
        list_frame = ctk.CTkFrame(self, corner_radius=12, border_width=1)
        list_frame.pack(fill="both", expand=True, padx=16, pady=8)

        self.scroll = ctk.CTkScrollableFrame(list_frame)
        self.scroll.pack(fill="both", expand=True, padx=8, pady=8)

        header = ctk.CTkFrame(self.scroll)
        header.pack(fill="x", padx=0, pady=(0, 6))
        ctk.CTkLabel(header, text="Pilih", width=80).grid(
            row=0, column=0, padx=8, sticky="w")
        ctk.CTkLabel(header, text="Repository", width=360).grid(
            row=0, column=1, padx=8, sticky="w")
        ctk.CTkLabel(header, text="Visibility", width=90).grid(
            row=0, column=2, padx=8, sticky="w")
        ctk.CTkLabel(header, text="Deskripsi").grid(
            row=0, column=3, padx=8, sticky="w")

        # Log area
        bottom = ctk.CTkFrame(self, corner_radius=12, border_width=1)
        bottom.pack(fill="both", padx=16, pady=(8, 16))

        ctk.CTkLabel(bottom, text="Log:").pack(
            anchor="w", padx=12, pady=(10, 0))
        self.log_text = ctk.CTkTextbox(bottom, height=160)
        self.log_text.pack(fill="both", expand=False, padx=12, pady=12)
        self.log_text.configure(state="disabled")

        self._log(
            "Siap. Masukkan token lalu klik 'Cek Akun', kemudian 'Muat Repo'.")

    def _toggle_token_show(self, entry: ctk.CTkEntry):
        entry.configure(show="" if self.show_token_var.get() else "•")

    def _log(self, msg: str):
        timestamp = time.strftime("%H:%M:%S")
        self.log_q.put(f"[{timestamp}] {msg}\n")

    def _pump_logs(self):
        try:
            while True:
                line = self.log_q.get_nowait()
                self.log_text.configure(state="normal")
                self.log_text.insert("end", line)
                self.log_text.see("end")
                self.log_text.configure(state="disabled")
        except queue.Empty:
            pass
        self.after(150, self._pump_logs)

    def _start_log_pump(self):
        self.after(150, self._pump_logs)

    # ---------- Actions ----------
    def _on_auth(self):
        token = self.token_var.get().strip()
        if not token:
            messagebox.showwarning(APP_TITLE, "Token belum diisi.")
            return
        self._log("Memeriksa token...")

        def run():
            try:
                self.client = GitHubClient(token)
                user = self.client.get_user()
                login = user.get("login", "")
                self.username_var.set(login)
                self._log(f"Berhasil autentikasi sebagai @{login}.")
                if self.simpan_token.get():
                    self.cfg["token"] = token
                    save_config(self.cfg)
                    self._log("Token disimpan ke config.")
                else:
                    if "token" in self.cfg:
                        del self.cfg["token"]
                        save_config(self.cfg)
                        self._log("Token dihapus dari config.")
            except Exception as e:
                self._log(f"Error: {e}")
                messagebox.showerror(APP_TITLE, "Autentikasi gagal.")

        threading.Thread(target=run, daemon=True).start()

    def _on_load_repos(self):
        if not self.client:
            messagebox.showwarning(APP_TITLE, "Silakan autentikasi dulu.")
            return
        self._log("Memuat repository...")

        def run():
            try:
                repos = self.client.list_repos_paged()
                normalized = []
                for r in repos:
                    normalized.append({
                        "name": r.get("name", ""),
                        "full_name": r.get("full_name", ""),
                        "private": bool(r.get("private")),
                        "description": r.get("description") or "",
                        "owner_login": (r.get("owner") or {}).get("login", ""),
                    })
                self.repo_items = normalized
                self._log(f"Ditemukan {len(self.repo_items)} repository.")
                self._rebuild_repo_list()
            except Exception as e:
                self._log(f"Error: {e}")
                messagebox.showerror(APP_TITLE, "Gagal memuat repository.")
        threading.Thread(target=run, daemon=True).start()

    def _clear_repo_rows(self):
        for child in list(self.scroll.winfo_children())[1:]:
            child.destroy()
        self.repo_vars.clear()

    def _rebuild_repo_list(self):
        self.after(0, self._render_repo_rows)

    def _render_repo_rows(self):
        self._clear_repo_rows()
        filtered = self._filtered_items()
        for idx, repo in enumerate(filtered):
            row = ctk.CTkFrame(self.scroll, fg_color="transparent")
            row.pack(fill="x", padx=0, pady=2)

            var = BooleanVar(value=False)
            self.repo_vars.append((var, repo))

            ctk.CTkCheckBox(row, text="", variable=var, width=60).grid(
                row=0, column=0, padx=8, sticky="w")
            ctk.CTkLabel(row, text=repo["full_name"], anchor="w", wraplength=400).grid(
                row=0, column=1, padx=8, sticky="w")
            visibility = "private" if repo["private"] else "public"
            ctk.CTkLabel(row, text=visibility, width=90).grid(
                row=0, column=2, padx=8, sticky="w")
            ctk.CTkLabel(row, text=repo["description"][:120], wraplength=300).grid(
                row=0, column=3, padx=8, sticky="w")

        self._log(f"Ditampilkan {len(filtered)} baris sesuai filter.")

    def _filtered_items(self):
        kw = self.filter_var.get().strip().lower()
        inc_priv = self.include_private.get()
        inc_pub = self.include_public.get()
        out = []
        for r in self.repo_items:
            if r["private"] and not inc_priv:
                continue
            if (not r["private"]) and not inc_pub:
                continue
            name_hit = (kw in r["name"].lower()) or (
                kw in r["full_name"].lower())
            desc_hit = kw and (kw in (r["description"] or "").lower())
            if kw:
                if not (name_hit or desc_hit):
                    continue
            out.append(r)
        return out

    def _apply_filter(self):
        self._rebuild_repo_list()

    def _select_all(self, value: bool):
        for var, _ in self.repo_vars:
            var.set(value)

    def _selected_repos(self):
        return [repo for var, repo in self.repo_vars if var.get()]

    def _on_delete_selected(self):
        selected = self._selected_repos()
        if not selected:
            messagebox.showinfo(APP_TITLE, "Tidak ada repo yang dipilih.")
            return

        msg = f"Anda akan menghapus {len(selected)} repo.\nLanjutkan?"
        if not messagebox.askyesno(APP_TITLE, msg, icon="warning"):
            return

        is_dry = self.dry_run.get()
        if is_dry:
            self._log("Mode Dry Run aktif: simulasi saja.")
        self._log(f"Memulai penghapusan {len(selected)} repo...")

        def run():
            ok, fail = 0, 0
            for r in selected:
                owner = r["owner_login"]
                repo = r["name"]
                target = f"{owner}/{repo}"
                if is_dry:
                    self._log(f"[SIMULASI] Akan menghapus: {target}")
                    ok += 1
                    continue
                success, err = self.client.delete_repo(owner, repo)
                if success:
                    ok += 1
                    self._log(f"BERHASIL: {target}")
                else:
                    fail += 1
                    self._log(f"GAGAL: {target} -> {err}")
                time.sleep(0.2)
            self._log(f"Selesai. Berhasil: {ok}, Gagal: {fail}.")
        threading.Thread(target=run, daemon=True).start()


if __name__ == "__main__":
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    app = GitHubDeleterApp()
    app.mainloop()
