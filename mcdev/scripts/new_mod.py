#!/usr/bin/env python3
"""
Создать новый мод NeoForge 26.2 из шаблона плагина mcdev.

  python new_mod.py --id mymod --name "My Mod" [--package com.mymod] [--class MyMod]
                    [--dir ./mymod] [--neo 26.2.0.75]
                    [--side both|server] [--description "..."] [--no-build] [--no-git]

Что делает: копирует template/ с подстановками, git init + первый коммит, junction mc-sources
на общую копию исходников этой версии (если есть), пробная сборка --offline.
"""
import argparse
import glob
import os
import re
import shutil
import subprocess
import sys

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(PLUGIN, "template")
HOME = os.path.expanduser("~")
TEXT_EXT = {".gradle", ".properties", ".java", ".toml", ".json", ".md", ".txt", ".bat", ""}


def camel(mod_id):
    return "".join(p.capitalize() for p in re.split(r"[_\-]", mod_id))


def escape_props(s):
    return "".join(c if ord(c) < 128 else "\\u%04x" % ord(c) for c in s)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--package")
    ap.add_argument("--class", dest="cls")
    ap.add_argument("--dir")
    ap.add_argument("--neo", default="26.2.0.75")
    ap.add_argument("--side", default="both", choices=["both", "server"])
    ap.add_argument("--description", default="")
    ap.add_argument("--author", help="автор в mods.toml (по умолчанию git config user.name)")
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--no-git", action="store_true")
    a = ap.parse_args()

    if not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", a.id):
        sys.exit("mod id: [a-z][a-z0-9_]{1,63}")
    pkg = a.package or f"com.{a.id}"
    cls = a.cls or camel(a.id)
    dest = os.path.abspath(a.dir or os.path.join(os.getcwd(), a.id))
    if os.path.exists(dest) and os.listdir(dest):
        sys.exit(f"папка {dest} уже существует и не пуста")

    side_text = ("**СЕРВЕРНЫЙ** (клиентам не нужен): никакого клиентского кода, сетевых каналов не регистрировать."
                 if a.side == "server" else
                 "**ДВУСТОРОННИЙ** (раздаётся паком): СЕРВЕР — вся логика; КЛИЕНТ — только визуал/звук/ввод.")
    author = a.author
    if not author:
        r = subprocess.run(["git", "config", "user.name"], capture_output=True, text=True)
        author = r.stdout.strip() or "Unknown"
    subs = {
        "__AUTHOR__": author,
        "__MODID__": a.id,
        "__MODNAME_ESCAPED__": escape_props(a.name),
        "__MODNAME__": a.name,
        "__PACKAGE__": pkg,
        "__PKGPATH__": pkg.replace(".", "/"),
        "__CLASS__": cls,
        "__NEO__": a.neo,
        "__DESCRIPTION__": a.description or a.name,
        "__SIDE_TEXT__": side_text,
        "__SIDE_DEPLOY__": ("только в mods сервера" if a.side == "server" else "в mods сервера И всем клиентам (пак)"),
    }

    def sub(s):
        for k, v in subs.items():
            s = s.replace(k, v)
        return s

    for root, dirs, files in os.walk(TEMPLATE):
        rel = os.path.relpath(root, TEMPLATE)
        out_dir = os.path.join(dest, sub(rel.replace("\\", "/")) if rel != "." else "")
        os.makedirs(out_dir, exist_ok=True)
        for f in files:
            src = os.path.join(root, f)
            name = ".gitignore" if f == "gitignore.txt" and rel == "." else sub(f)
            dst = os.path.join(out_dir, name)
            ext = os.path.splitext(f)[1]
            if ext in TEXT_EXT and not f.endswith(".jar"):
                with open(src, encoding="utf-8") as fi:
                    txt = sub(fi.read())
                with open(dst, "w", encoding="utf-8", newline="") as fo:
                    fo.write(txt)
            else:
                shutil.copy2(src, dst)
    if a.side == "server":
        shutil.rmtree(os.path.join(dest, "src", "main", "java", *pkg.split("."), "client"), ignore_errors=True)
    print(f"создан {dest}")

    # mc-sources: общая копия исходников этой версии
    src_dir = os.path.join(HOME, ".mcdev", "sources", a.neo)
    if os.path.isdir(src_dir) and os.listdir(src_dir):
        link = os.path.join(dest, "mc-sources")
        if os.name == "nt":  # junction не требует прав админа
            subprocess.run(["cmd", "/c", "mklink", "/J", link, src_dir], capture_output=True)
        else:
            os.symlink(src_dir, link, target_is_directory=True)
        print(f"mc-sources -> {src_dir}")
    else:
        print("mc-sources нет: после первой сборки вызвать инструмент mc_sources")

    if not a.no_git:
        subprocess.run(["git", "init", "-q"], cwd=dest)
        subprocess.run(["git", "add", "-A"], cwd=dest)
        subprocess.run(["git", "commit", "-q", "-m",
                        f"Каркас мода {a.name} из шаблона mcdev"],
                       cwd=dest)
        print("git: первый коммит")

    if not a.no_build:
        # Готовый дистрибутив Gradle 9.x из кэша (wrapper бывает битым), иначе gradlew проекта.
        name = "gradle.bat" if os.name == "nt" else "gradle"
        exe = sorted(glob.glob(os.path.join(HOME, ".gradle", "wrapper", "dists", "gradle-9.*", "*",
                                            "gradle-*", "bin", name)), reverse=True)
        cmd = [exe[0] if exe else os.path.join(dest, "gradlew.bat" if os.name == "nt" else "gradlew"),
               "build", "--offline", "-q"]
        r = subprocess.run(cmd, cwd=dest, capture_output=True)
        out = (r.stdout + r.stderr).decode("utf-8", "replace")
        print("сборка:", "OK" if r.returncode == 0 else "УПАЛА\n" + out[-3000:])
        if r.returncode != 0 and "offline" in out.lower():
            print("подсказка: этой версии NeoForge нет в оффлайн-кэше — собрать без --offline")


if __name__ == "__main__":
    main()
