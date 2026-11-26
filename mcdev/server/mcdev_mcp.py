#!/usr/bin/env python3
"""
mcdev — MCP-сервер для разработки модов Minecraft (NeoForge 26.x) из Claude Code.

Что даёт:
  * сборка проекта с разбором ошибок компилятора;
  * запуск клиента/сервера мода НАПРЯМУЮ через java (командные строки берёт init-скрипт
    gradle/mcdev-launch.init.gradle) — сколько угодно экземпляров, любой ник, авто-вход в мир;
  * в каждый запуск кладётся dev-агент mcagent (bin/mcagent.jar) — HTTP-пульт внутри игры:
    команды с выводом, скриншоты (прямо картинкой), состояние, ввод, клики по GUI, запросы мира;
  * логи и краш-репорты с выжимкой; исходники Minecraft/NeoForge для сверки API.

Только стандартная библиотека Python: протокол MCP (JSON-RPC по stdio) реализован вручную.
"""
import base64
import ctypes
import datetime as dt
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
import uuid
import zipfile

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOME = os.path.expanduser("~")
MCDEV_HOME = os.path.join(HOME, ".mcdev")
INSTANCES_DIR = os.path.join(MCDEV_HOME, "instances")
INIT_SCRIPT = os.path.join(PLUGIN_ROOT, "gradle", "mcdev-launch.init.gradle")
AGENT_JAR = os.path.join(PLUGIN_ROOT, "bin", "mcagent.jar")
# По умолчанию ищем проекты в текущей папке и рядом с ней (Claude Code запускает сервер из папки проекта).
DEFAULT_ROOTS = list(dict.fromkeys([os.getcwd(), os.path.dirname(os.getcwd())]))
ROOTS = [p for p in os.environ.get("MCDEV_ROOTS", "").split(os.pathsep) if p] or DEFAULT_ROOTS

# Что MCP-сервер сам запустил в этой сессии: id -> Popen (чтобы видеть код выхода)
PROCS = {}


# ============================================================================ утилиты

def log(*a):
    print("[mcdev]", *a, file=sys.stderr, flush=True)


def pid_alive(pid):
    """os.kill(pid, 0) на Windows УБИВАЕТ процесс (0 == CTRL_C_EVENT), поэтому через WinAPI."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
    k32.CloseHandle(h)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def kill_tree(pid):
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def read_props(path):
    props = {}
    if not os.path.isfile(path):
        return props
    # gradle.properties читается Gradle как ISO-8859-1; значения с \uXXXX — раскодируем
    with open(path, "rb") as f:
        for raw in f.read().decode("latin-1").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            # раскодируем только \uXXXX; прочие обратные слэши (пути, minecraft\:flat) не трогаем
            v = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), v)
            props[k.strip()] = v.strip()
    return props


def tail(path, n=60):
    if not path or not os.path.isfile(path):
        return ""
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - 400_000))
        data = f.read().decode("utf-8", "replace")
    return "\n".join(data.splitlines()[-n:])


def now_iso():
    return dt.datetime.now().strftime("%H:%M:%S")


# ============================================================================ проекты

def find_projects():
    res = []
    for root in ROOTS:
        if not os.path.isdir(root):
            continue
        for name in sorted(os.listdir(root)):
            d = os.path.join(root, name)
            gp = os.path.join(d, "gradle.properties")
            if os.path.isfile(gp) and os.path.isfile(os.path.join(d, "build.gradle")):
                p = read_props(gp)
                if "mod_id" in p:
                    res.append((name, d, p))
    return res


def resolve_project(project):
    """Проект — путь к папке, имя папки или mod_id."""
    if not project:
        cwd = os.getcwd()
        if os.path.isfile(os.path.join(cwd, "gradle.properties")):
            return cwd
        raise ValueError("укажите project (путь к папке, имя папки из MCDEV_ROOTS или mod_id)")
    if os.path.isdir(project):
        return os.path.abspath(project)
    for name, d, p in find_projects():
        if project.lower() in (name.lower(), p.get("mod_id", "").lower()):
            return d
    raise ValueError(f"проект «{project}» не найден в {ROOTS}")


def gradle_cmd(project_dir):
    """Локальный дистрибутив нужной версии (wrapper тут бывает битым), иначе gradlew."""
    wp = os.path.join(project_dir, "gradle", "wrapper", "gradle-wrapper.properties")
    ver = None
    if os.path.isfile(wp):
        m = re.search(r"gradle-([\d.]+)-(?:bin|all)\.zip", open(wp, encoding="utf-8").read())
        if m:
            ver = m.group(1)
    exe = "gradle.bat" if os.name == "nt" else "gradle"
    cands = []
    if ver:
        cands += glob.glob(os.path.join(HOME, ".gradle", "wrapper", "dists", f"gradle-{ver}-*", "*", f"gradle-{ver}", "bin", exe))
    cands += sorted(glob.glob(os.path.join(HOME, ".gradle", "wrapper", "dists", "gradle-9.*", "*", "gradle-*", "bin", exe)), reverse=True)
    if cands:
        return [cands[0]]
    return [os.path.join(project_dir, "gradlew.bat" if os.name == "nt" else "gradlew")]


JAVAC_ERR = re.compile(r"^(.*\.java):(\d+): (error|warning): (.*)$")


def run_gradle(project_dir, tasks, offline=True, timeout=900, extra=None):
    cmd = gradle_cmd(project_dir) + list(tasks) + ["--console=plain"]
    if offline:
        cmd.append("--offline")
    cmd += extra or []
    t0 = time.time()
    p = subprocess.run(cmd, cwd=project_dir, capture_output=True, timeout=timeout,
                       env=dict(os.environ, JAVA_TOOL_OPTIONS=os.environ.get("JAVA_TOOL_OPTIONS", "")))
    out = (p.stdout + p.stderr).decode("utf-8", "replace")
    return p.returncode, out, time.time() - t0


# Переименования 1.21 → 26.x, на которых чаще всего спотыкается код «по памяти»
RENAME_HINTS = {
    "ResourceLocation": "в 26.x это net.minecraft.resources.Identifier (Identifier.fromNamespaceAndPath / parse)",
    "ResourceLocationArgument": "в 26.x — IdentifierArgument",
    "location()": "ResourceKey.location() → identifier()",
    "displayClientMessage": "ServerPlayer#sendOverlayMessage(Component) / sendSystemMessage",
    "hasPermission(int)": "Commands.hasPermission(new PermissionCheck.Require(Permissions.COMMANDS_GAMEMASTER)); игрок — permissions().hasPermission(...)",
    "hasPermissions": "player.permissions().hasPermission(Permissions.COMMANDS_GAMEMASTER)",
    "hideGui": "флага нет: mc.gui.hud.isHidden() / mc.gui.hud.toggle()",
    "setScreen": "экран: mc.gui.setScreen(...) (у Minecraft метода нет)",
    "GuiGraphics": "в 26.x — GuiGraphicsExtractor (extract-модель экранов)",
    "VillagerTradesEvent": "в 26.x нет: торговля data-driven (villager_trade / trade_set)",
    "getGuiLeft": "getLeftPos()",
    "getGuiTop": "getTopPos()",
    "getSlotUnderMouse": "getHoveredSlot()",
    "LEVEL_GAMEMASTERS": "PermissionCheck.Require(Permissions.COMMANDS_GAMEMASTER)",
    "CompoundTag": "сохранение сущностей в 26.x — ValueOutput/ValueInput (putFloat/getFloatOr...)",
    "render(": "рендер сущностей 26.x: extractRenderState + submit(state, pose, SubmitNodeCollector, camera)",
}


def summarize_gradle(out, ok, project_dir=None):
    lines = out.splitlines()
    blocks = []
    i = 0
    while i < len(lines):
        m = JAVAC_ERR.match(lines[i].strip())
        if m and m.group(3) == "error":
            body = []
            j = i + 1
            while j < len(lines) and lines[j].strip() and not JAVAC_ERR.match(lines[j].strip()) \
                    and not re.match(r"^\s*\d+ errors?$", lines[j]) and not lines[j].startswith("*"):
                body.append(lines[j].strip())
                j += 1
            path = m.group(1)
            if project_dir and os.path.isabs(path):
                try:
                    path = os.path.relpath(path, project_dir)
                except ValueError:
                    pass
            blocks.append((path, m.group(2), m.group(4), body))
            i = j
        else:
            i += 1
    res = {"ok": ok}
    if blocks:
        # javac печатает каждую ошибку дважды (в поток и в итог Gradle) — ключ без отступов
        seen, uniq, hints = set(), [], {}
        for path, line, msg, body in blocks:
            key = (path, line, msg, " ".join(b for b in body if b.startswith("symbol")))
            if key in seen:
                continue
            seen.add(key)
            detail = [b for b in body if b.startswith(("symbol", "location", "required", "found", "reason"))]
            code = next((b for b in body if not b.startswith(("symbol", "location", "required", "found", "reason", "^"))), "")
            uniq.append(f"{path}:{line}: {msg}" + (f" | {code}" if code else "") +
                        ("".join(f"\n    {d}" for d in detail)))
            for k, v in RENAME_HINTS.items():
                if k.rstrip("(") in " ".join(detail + [code]) and ("symbol" in " ".join(detail) or "cannot find" in msg):
                    hints[k] = v
        res["compile_errors"] = uniq[:40]
        if len(uniq) > 40:
            res["more_errors"] = len(uniq) - 40
        if hints:
            res["hints_26x"] = hints
    if not ok and not blocks:
        wrong = []
        grab = False
        for l in lines:
            if l.startswith("* What went wrong:"):
                grab = True
                continue
            if grab:
                if l.startswith("* Try:"):
                    break
                wrong.append(l)
        res["what_went_wrong"] = "\n".join(wrong).strip()[:3000]
        res["tail"] = "\n".join(lines[-40:])
    tests = re.findall(r"(\d+) tests? completed, (\d+) failed", out)
    if tests:
        res["tests"] = tests
    return res


# ============================================================================ реестр экземпляров

def instances(include_dead=False):
    res = []
    if not os.path.isdir(INSTANCES_DIR):
        return res
    for f in glob.glob(os.path.join(INSTANCES_DIR, "*.json")):
        try:
            info = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        alive = pid_alive(info.get("pid", -1))
        if not alive and not include_dead:
            try:
                os.remove(f)
            except OSError:
                pass
            continue
        info["alive"] = alive
        res.append(info)
    res.sort(key=lambda i: i.get("started", 0))
    return res


def get_instance(ref=None):
    inst = instances()
    if not inst:
        raise ValueError("нет запущенных экземпляров (mc_launch)")
    if ref in (None, ""):
        if len(inst) == 1:
            return inst[0]
        # по умолчанию — клиент, если он один
        clients = [i for i in inst if i["side"] == "client"]
        if len(clients) == 1:
            return clients[0]
        raise ValueError("несколько экземпляров, укажите instance: " +
                         ", ".join(f"{i['id']} ({i['label']}/{i['side']})" for i in inst))
    for i in inst:
        if ref in (i["id"], i.get("label"), str(i["pid"])) or i["id"].startswith(ref):
            return i
    for i in inst:
        if ref.lower() == i["side"]:
            return i
    raise ValueError(f"экземпляр «{ref}» не найден")


# Системный прокси (HTTP_PROXY) агенту не нужен и может перехватить запрос — отключаем явно
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def agent(inst, path, body=None, timeout=60):
    url = f"http://127.0.0.1:{inst['port']}{path}"
    data = json.dumps(body or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json"})
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.URLError as e:
        if isinstance(e, urllib.error.HTTPError):
            try:
                payload = json.loads(e.read().decode("utf-8"))
            except Exception:
                payload = {"error": str(e)}
            raise RuntimeError(f"агент {path}: {payload.get('error', payload)}")
        raise RuntimeError(f"агент {inst.get('id')} недоступен на порту {inst.get('port')}: {e.reason}")


# ============================================================================ логи и краши

EXC_START = re.compile(r"^(?:Caused by: |Exception in thread .*?)?([\w.$]+(?:Exception|Error|Throwable))(?::|$)")


def extract_problems(text, limit=25):
    """ERROR/WARN-строки и стектрейсы, без повторов. Стек режется до кадров, где есть смысл."""
    lines = text.splitlines()
    out, seen = [], set()
    i = 0
    while i < len(lines):
        l = lines[i]
        is_err = "/ERROR]" in l or "[ERROR]" in l or " ERROR " in l or "/FATAL]" in l
        is_warn = "/WARN]" in l or "[WARN]" in l
        m = EXC_START.match(l.strip())
        if is_err or m or (is_warn and "mcagent" not in l):
            block = [l]
            j = i + 1
            frames = 0
            while j < len(lines) and (lines[j].startswith("\tat ") or lines[j].startswith("Caused by")
                                      or lines[j].strip().startswith("at ") or lines[j].strip().startswith("...")
                                      or EXC_START.match(lines[j].strip())):
                s = lines[j]
                if "at " in s:
                    frames += 1
                    if frames > 8 and "Caused by" not in s:
                        j += 1
                        continue
                block.append(s)
                j += 1
            key = re.sub(r"^\[[^\]]*\] ", "", re.sub(r"\d{2}:\d{2}:\d{2}", "", block[0]))[:200]
            if key not in seen:
                seen.add(key)
                out.append("\n".join(block))
            i = j
        else:
            i += 1
    # Типовой шум dev-запуска, который не про наш мод
    noise = ("Missing sound for event", "narrator", "Realms", "Couldn't load texture", "joystick",
             "Unable to load", "Failed to verify authentication", "session service", "YggdrasilServicesKeyInfo",
             "Telemetry", "shader cache", "is not a known option", "oshi.", "Perflib", "performance object",
             "Ambiguity between arguments", "does not use sampler", "missing Services public key",
             "[mcagent]", "dev.mcdev.agent", "Missing translation key for rename", "Ignored advancement",
             "version differences that were not resolved", "Reference map", "@Mixin target", "Unable to locate English counter")
    out = [b for b in out if not any(n.lower() in b.lower() for n in noise)]
    return out[:limit]


def crash_summary(game_dir, since=0):
    reports = sorted(glob.glob(os.path.join(game_dir, "crash-reports", "*.txt")), key=os.path.getmtime)
    reports = [r for r in reports if os.path.getmtime(r) >= since]
    if not reports:
        return None
    path = reports[-1]
    text = open(path, encoding="utf-8", errors="replace").read()
    desc = re.search(r"^Description: (.*)$", text, re.M)
    lines = text.splitlines()
    exc = []
    for i, l in enumerate(lines):
        if desc and l.startswith("Description:"):
            exc = lines[i + 2:i + 26]
            break
    suspects = re.search(r"Suspected Mods?:(.*?)\n\n", text, re.S)
    return {
        "file": path,
        "description": desc.group(1) if desc else None,
        "exception": "\n".join(exc),
        "suspected_mods": suspects.group(1).strip() if suspects else None,
    }


def log_path(game_dir):
    p = os.path.join(game_dir, "logs", "latest.log")
    if os.path.isfile(p):
        return p
    return os.path.join(game_dir, "mcdev-stdout.log")


# ============================================================================ запуск

OPTIONS_DEFAULTS = {
    # Автоматизация: не вставать на паузу без фокуса, не показывать экран приветствия
    "pauseOnLostFocus": "false",
    "onboardAccessibility": "false",
    "skipMultiplayerWarning": "true",
    "joinedFirstServer": "true",
    "tutorialStep": "none",
    "narrator": "0",
}


def patch_options(game_dir, mute):
    path = os.path.join(game_dir, "options.txt")
    lines = open(path, encoding="utf-8").read().splitlines() if os.path.isfile(path) else []
    want = dict(OPTIONS_DEFAULTS)
    if mute:
        want["soundCategory_master"] = "0.0"
    keys = {l.split(":", 1)[0]: i for i, l in enumerate(lines) if ":" in l}
    for k, v in want.items():
        if k in keys:
            lines[keys[k]] = f"{k}:{v}"
        else:
            lines.append(f"{k}:{v}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def patch_server_props(game_dir, overrides):
    path = os.path.join(game_dir, "server.properties")
    lines = open(path, encoding="utf-8").read().splitlines() if os.path.isfile(path) else []
    want = {"online-mode": "false", "pause-when-empty-seconds": "0", "spawn-protection": "0",
            "enforce-secure-profile": "false"}
    if not lines:
        want.update({"level-type": "minecraft\\:flat", "motd": "mcdev test", "difficulty": "peaceful"})
    want.update({k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in (overrides or {}).items()})
    keys = {l.split("=", 1)[0]: i for i, l in enumerate(lines) if "=" in l and not l.startswith("#")}
    for k, v in want.items():
        if k in keys:
            lines[keys[k]] = f"{k}={v}"
        else:
            lines.append(f"{k}={v}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    props = dict(l.split("=", 1) for l in lines if "=" in l and not l.startswith("#"))
    return int(props.get("server-port", "25565") or 25565)


def jar_mod_ids(jar):
    try:
        with zipfile.ZipFile(jar) as z:
            txt = z.read("META-INF/neoforge.mods.toml").decode("utf-8", "replace")
            return set(re.findall(r'modId\s*=\s*"([^"]+)"', txt.split("[[dependencies")[0]))
    except Exception:
        return set()


def prepare_mods(game_dir, own_mod_ids, extra_mods, mods_from):
    mods = os.path.join(game_dir, "mods")
    os.makedirs(mods, exist_ok=True)
    # старые копии агента — прочь, кладём свежую
    for old in glob.glob(os.path.join(mods, "mcagent*.jar")):
        os.remove(old)
    shutil.copy2(AGENT_JAR, os.path.join(mods, "mcagent.jar"))
    copied, skipped = [], []
    sources = []
    if mods_from:
        sources += sorted(glob.glob(os.path.join(mods_from, "*.jar")))
    sources += list(extra_mods or [])
    for jar in sources:
        ids = jar_mod_ids(jar)
        if ids & own_mod_ids:
            # мод проекта грузится из build/classes — вторая копия из jar дала бы дубль
            skipped.append(os.path.basename(jar))
            continue
        dst = os.path.join(mods, os.path.basename(jar))
        if not os.path.isfile(dst) or os.path.getmtime(dst) < os.path.getmtime(jar):
            shutil.copy2(jar, dst)
        copied.append(os.path.basename(jar))
    return copied, skipped


def dump_launch(project_dir, offline=True):
    code, out, secs = run_gradle(project_dir, ["-I", INIT_SCRIPT, "mcdevDumpLaunch"], offline=offline)
    if code != 0:
        s = summarize_gradle(out, False, project_dir)
        raise RuntimeError("сборка/подготовка запуска упала:\n" + json.dumps(s, ensure_ascii=False, indent=1))
    return json.load(open(os.path.join(project_dir, "build", "mcdev-launch.json"), encoding="utf-8")), secs


def replace_arg(args, flag, value):
    args = list(args)
    if flag in args:
        i = args.index(flag)
        if value is None:
            del args[i:i + 2]
        else:
            args[i + 1] = value
    elif value is not None:
        args += [flag, value]
    return args


def expand_argfiles(args):
    """Разворачивает @файлы MDG в список, чтобы менять --username/--gameDir внутри."""
    res = []
    for a in args:
        if a.startswith("@"):
            path = a[1:].replace("\\\\", "\\")
            if os.path.isfile(path):
                for line in open(path, encoding="utf-8").read().splitlines():
                    line = line.strip()
                    if line and not line.startswith("#"):
                        res.append(line.replace("\\\\", "\\"))
                continue
        res.append(a)
    return res


def launch(a):
    project_dir = resolve_project(a.get("project"))
    props = read_props(os.path.join(project_dir, "gradle.properties"))
    side = a.get("side", "client")
    run_name = a.get("run") or ("runClient" if side == "client" else "runServer")
    if not os.path.isfile(AGENT_JAR):
        raise RuntimeError(f"нет {AGENT_JAR} — соберите агент: mcdev/agent-mod, gradle build, скопируйте jar")

    specs, secs = dump_launch(project_dir, offline=a.get("offline", True))
    if run_name not in specs or "error" in specs[run_name]:
        raise RuntimeError(f"нет run-задачи {run_name}; есть: {', '.join(specs)}")
    spec = specs[run_name]

    label = a.get("name") or ("server" if side == "server" else "Dev")
    iid = f"{props.get('mod_id', 'mod')}-{label}-{uuid.uuid4().hex[:6]}"

    # Папка игры: по умолчанию папка run-задачи (там миры, конфиги). Если она уже занята другим
    # живым экземпляром (второй клиент), берём run-mcdev/<ник>.
    game_dir = a.get("game_dir") or spec["dir"]
    busy = {os.path.normcase(os.path.abspath(i["gameDir"])) for i in instances()}
    if not a.get("game_dir") and os.path.normcase(os.path.abspath(game_dir)) in busy:
        game_dir = os.path.join(project_dir, "run-mcdev", label)
    os.makedirs(game_dir, exist_ok=True)

    own_ids = {props.get("mod_id", "")}
    copied, skipped = prepare_mods(game_dir, own_ids, a.get("extra_mods"), a.get("mods_from"))

    jvm = list(spec["jvm"])
    jvm += [f"-Dmcagent.id={iid}", f"-Dmcagent.label={label}"]
    for k, v in (a.get("sysprops") or {}).items():
        jvm.append(f"-D{k}={v}")
    jvm += list(a.get("jvm_args") or [])
    args = expand_argfiles(spec["args"])
    args = replace_arg(args, "--gameDir", game_dir if "--gameDir" in args else None)

    notes = []
    if side == "client":
        patch_options(game_dir, a.get("mute", True))
        args = replace_arg(args, "--username", label)
        if a.get("world"):
            world = a["world"]
            saves = os.path.join(game_dir, "saves")
            if a.get("world_from"):
                src = a["world_from"]
                if not os.path.isdir(src):
                    src = os.path.join(project_dir, "run", "saves", src)
                dst = os.path.join(saves, world)
                if os.path.isdir(dst):
                    shutil.rmtree(dst)
                shutil.copytree(src, dst, ignore=shutil.ignore_patterns("session.lock"))
                notes.append(f"мир {world} пересоздан из {src}")
            lock = os.path.join(saves, world, "session.lock")
            if os.path.isfile(lock):
                try:
                    os.remove(lock)
                    notes.append("снят висячий session.lock")
                except OSError:
                    raise RuntimeError(f"мир {world} занят другим процессом (session.lock)")
            if not os.path.isdir(os.path.join(saves, world)):
                have = os.listdir(saves) if os.path.isdir(saves) else []
                notes.append(f"мира {world} нет — будет создан новый (есть: {', '.join(have) or 'ничего'})")
            args += ["--quickPlaySingleplayer", world]
        elif a.get("join"):
            j = a["join"]
            if j == "server":
                srv = [i for i in instances() if i["side"] == "server"]
                if not srv:
                    raise RuntimeError("join=server, но сервер не запущен")
                port = read_props(os.path.join(srv[-1]["gameDir"], "server.properties")).get("server-port", "25565")
                j = f"127.0.0.1:{port}"
            # НЕ localhost: он уходит в IPv6 ::1 и получает Permission denied
            args += ["--quickPlayMultiplayer", j.replace("localhost", "127.0.0.1")]
    else:
        eula = os.path.join(game_dir, "eula.txt")
        accepted = os.path.isfile(eula) and "eula=true" in open(eula, encoding="utf-8").read()
        base_eula = os.path.join(spec["dir"], "eula.txt")
        if not accepted and os.path.normcase(game_dir) != os.path.normcase(spec["dir"]) and                 os.path.isfile(base_eula) and "eula=true" in open(base_eula, encoding="utf-8").read():
            # Пользователь уже принял EULA для тестового сервера этого проекта (run/) — та же цель
            shutil.copy2(base_eula, eula)
            accepted = True
            notes.append("EULA взят из run/eula.txt этого проекта")
        if not accepted:
            if a.get("accept_eula"):
                with open(eula, "w", encoding="utf-8") as f:
                    f.write("# Принято пользователем для тестового сервера mcdev\neula=true\n")
                notes.append("eula.txt принят (с согласия пользователя)")
            else:
                raise RuntimeError(
                    f"В {game_dir} не принят EULA Minecraft. Это решение пользователя: спросите его и, "
                    "если он согласен, повторите с accept_eula=true.")
        port = patch_server_props(game_dir, a.get("server_properties"))
        notes.append(f"порт сервера {port}")
        if "--nogui" not in args:
            args.append("--nogui")

    cmd = [spec["exe"]] + jvm + ["-cp", os.pathsep.join(spec["cp"]), spec["main"]] + args
    env = dict(os.environ)
    env.update(spec.get("env") or {})
    stdout_path = os.path.join(game_dir, "mcdev-stdout.log")
    t0 = time.time()
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    out = open(stdout_path, "wb")
    proc = subprocess.Popen(cmd, cwd=game_dir, env=env, stdout=out, stderr=subprocess.STDOUT,
                            stdin=subprocess.PIPE if side == "server" else subprocess.DEVNULL,
                            creationflags=flags)
    PROCS[iid] = proc

    result = {"instance": iid, "pid": proc.pid, "side": side, "label": label, "gameDir": game_dir,
              "log": log_path(game_dir), "prepare_seconds": round(secs, 1), "notes": notes}
    if copied:
        result["mods_copied"] = copied
    if skipped:
        result["mods_skipped_duplicates"] = skipped
    if not a.get("wait", True):
        return result
    return wait_ready(iid, proc, game_dir, t0, side, a, result)


def wait_ready(iid, proc, game_dir, t0, side, a, result):
    timeout = a.get("timeout", 300)
    want_world = side == "client" and (a.get("world") or a.get("join"))
    deadline = t0 + timeout
    inst = None
    stage = "запуск JVM"
    while time.time() < deadline:
        if proc.poll() is not None:
            result["error"] = f"процесс завершился с кодом {proc.returncode} на этапе «{stage}»"
            cr = crash_summary(game_dir, t0)
            if cr:
                result["crash"] = cr
            result["problems"] = extract_problems(tail(os.path.join(game_dir, "mcdev-stdout.log"), 400))
            result["log_tail"] = tail(os.path.join(game_dir, "mcdev-stdout.log"), 30)
            return result
        if inst is None:
            f = os.path.join(INSTANCES_DIR, iid + ".json")
            if os.path.isfile(f):
                try:
                    inst = json.load(open(f, encoding="utf-8"))
                    result["port"] = inst["port"]
                    stage = "загрузка модов/мира"
                except Exception:
                    inst = None
        else:
            try:
                if side == "server":
                    if agent(inst, "/ping", timeout=5).get("serverRunning"):
                        result["ready"] = True
                        break
                else:
                    st = agent(inst, "/client/state", timeout=10)
                    stage = "экран " + str(st.get("screen", "мир"))
                    if not want_world and st.get("screen") and "TitleScreen" in st["screen"]:
                        result["ready"] = True
                        break
                    if want_world and st.get("inWorld") and not st.get("screen"):
                        result["ready"] = True
                        result["state"] = st
                        break
            except Exception as e:
                stage = f"ожидание агента ({e})"
        time.sleep(1.0)
    else:
        result["error"] = f"не дождались готовности за {timeout} с (этап «{stage}»); процесс жив, см. log"
    result["seconds"] = round(time.time() - t0, 1)
    return result


def stop(a):
    ref = a.get("instance", "")
    targets = instances() if ref == "all" else [get_instance(ref)]
    res = []
    for inst in targets:
        pid = inst["pid"]
        how = "graceful"
        try:
            if a.get("force"):
                raise RuntimeError("force")
            if inst["side"] == "server":
                agent(inst, "/server/command", {"command": "stop"}, timeout=30)
            else:
                agent(inst, "/client/stop", timeout=10)
        except Exception:
            how = "kill"
            kill_tree(pid)
        deadline = time.time() + a.get("timeout", 60)
        while pid_alive(pid) and time.time() < deadline:
            time.sleep(0.5)
        if pid_alive(pid):
            kill_tree(pid)
            how = "kill (не вышел сам)"
            time.sleep(1)
        if how.startswith("kill"):
            # после убийства клиент/сервер оставляет session.lock — следующий запуск не войдёт в мир
            for lock in glob.glob(os.path.join(inst["gameDir"], "saves", "*", "session.lock")) + \
                        glob.glob(os.path.join(inst["gameDir"], "*", "session.lock")):
                try:
                    os.remove(lock)
                except OSError:
                    pass
        try:
            os.remove(os.path.join(INSTANCES_DIR, inst["id"] + ".json"))
        except OSError:
            pass
        res.append({"instance": inst["id"], "stopped": not pid_alive(pid), "how": how})
    return res


# ============================================================================ исходники

def make_dir_link(link, target):
    """Ссылка на папку: junction на Windows (не требует прав админа), symlink на остальных ОС."""
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", link, target], capture_output=True)
    else:
        os.symlink(target, link, target_is_directory=True)


def setup_sources(a):
    project_dir = resolve_project(a.get("project"))
    props = read_props(os.path.join(project_dir, "gradle.properties"))
    ver = props.get("neo_version")
    link = os.path.join(project_dir, "mc-sources")
    if os.path.isdir(link) and os.listdir(link) and not a.get("force"):
        return {"mc_sources": link, "note": "уже есть (force=true — пересоздать)", "target": os.path.realpath(link)}
    target = os.path.join(MCDEV_HOME, "sources", ver)
    if not (os.path.isdir(target) and os.listdir(target)):
        jars = []
        jars += glob.glob(os.path.join(project_dir, "build", "moddev", "artifacts", f"minecraft-patched-*{ver}*-sources.jar"))
        jars += glob.glob(os.path.join(project_dir, "build", "moddev", "artifacts", "*sources*.jar"))
        jars += glob.glob(os.path.join(HOME, ".gradle", "caches", "modules-2", "files-2.1", "net.neoforged", "neoforge",
                                       ver, "*", f"neoforge-{ver}-sources.jar"))
        jars = list(dict.fromkeys(jars))
        if not jars:
            raise RuntimeError(f"sources-jar для {ver} не найдены: сначала соберите проект (mc_build)")
        os.makedirs(target, exist_ok=True)
        for j in jars:
            with zipfile.ZipFile(j) as z:
                z.extractall(target)
    if os.path.lexists(link):
        if os.path.islink(link) or os.path.isdir(link):
            try:
                os.rmdir(link)  # снимает junction, не трогая цель
            except OSError:
                shutil.rmtree(link)
    make_dir_link(link, target)
    gi = os.path.join(project_dir, ".gitignore")
    if os.path.isfile(gi) and "mc-sources" not in open(gi, encoding="utf-8").read():
        with open(gi, "a", encoding="utf-8") as f:
            f.write("\nmc-sources/\n")
    return {"mc_sources": link, "target": target, "neo_version": ver}


# ============================================================================ запись сцен

def record_result(r, columns=4):
    files = [f for f in r["frames"] if os.path.isfile(f)]
    if not files:
        raise RuntimeError("кадры не записаны")
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return text({"frames": files, "note": "PIL не установлен — GIF не собран"})
    imgs = [Image.open(f).convert("RGB") for f in files]
    gif = os.path.join(r["dir"], "scene.gif")
    # Кадры сняты каждые every_ticks тиков по 50 мс — GIF играется в реальном темпе игры
    imgs[0].save(gif, save_all=True, append_images=imgs[1:], duration=max(20, r["every_ticks"] * 50), loop=0,
                 optimize=True)
    # Раскадровка: кадры сеткой, ширина листа не больше ~1600 px, номер кадра в углу
    w, h = imgs[0].size
    cols = max(1, min(columns, len(imgs)))
    scale = min(1.0, 1600 / (cols * w))
    tw, th = int(w * scale), int(h * scale)
    rows = (len(imgs) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, rows * th), (20, 20, 20))
    draw = ImageDraw.Draw(sheet)
    for i, im in enumerate(imgs):
        x, y = (i % cols) * tw, (i // cols) * th
        sheet.paste(im.resize((tw, th)), (x, y))
        label = f"{i} t+{i * r['every_ticks']}"
        draw.rectangle([x, y, x + 8 + 7 * len(label), y + 14], fill=(0, 0, 0))
        draw.text((x + 4, y + 2), label, fill=(255, 230, 80))
    sheet_path = os.path.join(r["dir"], "sheet.png")
    sheet.save(sheet_path)
    data = base64.b64encode(open(sheet_path, "rb").read()).decode("ascii")
    return [{"type": "image", "data": data, "mimeType": "image/png"},
            {"type": "text", "text": json.dumps({"gif": gif, "sheet": sheet_path, "frames": len(files),
                                                 "every_ticks": r["every_ticks"], "real_ticks": r.get("ticks")},
                                                ensure_ascii=False)}]


# ============================================================================ инструменты

def T(name, desc, props=None, required=None):
    return {"name": name, "description": desc,
            "inputSchema": {"type": "object", "properties": props or {}, "required": required or []}}


INST = {"type": "string", "description": "id/метка/сторона экземпляра (client|server|ник); можно опустить, если он один"}
PROJ = {"type": "string", "description": "путь к папке проекта, имя папки из MCDEV_ROOTS или mod_id"}

TOOLS = [
    T("mc_projects", "Список проектов модов (mod_id, версия NeoForge, тестовые миры в run/saves)."),
    T("mc_build", "Собрать проект gradle (по умолчанию build --offline) и вернуть разобранные ошибки компилятора.",
      {"project": PROJ, "tasks": {"type": "array", "items": {"type": "string"}, "description": "по умолчанию [\"build\"]"},
       "offline": {"type": "boolean"}}),
    T("mc_launch",
      "Запустить клиент или сервер проекта с dev-агентом mcagent и дождаться готовности. Клиент может сам войти "
      "в одиночный мир (world) или на сервер (join=\"server\" | \"host:port\"). Любое число экземпляров; второй "
      "клиент получает свою папку run-mcdev/<ник>. Сервер требует принятого EULA (accept_eula — только с согласия "
      "пользователя). mods_from — папка со сборкой модов (напр. <сервер>\\mods) для проверки совместимости.",
      {"project": PROJ, "side": {"type": "string", "enum": ["client", "server"]},
       "name": {"type": "string", "description": "ник клиента / метка сервера"},
       "world": {"type": "string", "description": "имя мира в <gameDir>/saves для авто-входа"},
       "world_from": {"type": "string", "description": "пересоздать мир копией этой папки (или имени мира из run/saves) — чистый мир на каждый прогон"},
       "join": {"type": "string"},
       "run": {"type": "string", "description": "имя run-задачи, если не runClient/runServer"},
       "game_dir": {"type": "string"},
       "sysprops": {"type": "object", "description": "-D свойства, напр. {\"mymod.autotest\":\"1\"}"},
       "jvm_args": {"type": "array", "items": {"type": "string"}},
       "extra_mods": {"type": "array", "items": {"type": "string"}, "description": "пути к jar"},
       "mods_from": {"type": "string"},
       "server_properties": {"type": "object"},
       "accept_eula": {"type": "boolean"},
       "mute": {"type": "boolean", "description": "звук 0 (по умолчанию true)"},
       "wait": {"type": "boolean"}, "timeout": {"type": "number"}, "offline": {"type": "boolean"}}),
    T("mc_instances", "Запущенные экземпляры (id, сторона, порт, папка, pid)."),
    T("mc_stop", "Остановить экземпляр (instance=\"all\" — все). Мягко, потом kill; снимает session.lock.",
      {"instance": INST, "force": {"type": "boolean"}}),
    T("mc_command",
      "Выполнить команду(ы) и вернуть их вывод. На сервере/в одиночной игре — с перехватом ответа, права консоли; "
      "as=<ник> — от имени игрока (@s, позиция); в одиночной игре по умолчанию от игрока клиента, as=\"\" — от консоли. Для клиента на удалённом сервере — отправка от игрока, ответ из чата.",
      {"instance": INST, "command": {"type": "string"}, "commands": {"type": "array", "items": {"type": "string"}},
       "as": {"type": "string"}, "via_client": {"type": "boolean", "description": "отправить от клиента по сети (проверка прав игрока)"}}),
    T("mc_screenshot", "Скриншот окна клиента — возвращается картинкой. hide_hud прячет HUD (F1).",
      {"instance": INST, "hide_hud": {"type": "boolean"}, "max_width": {"type": "number", "description": "по умолчанию 960"},
       "name": {"type": "string"}}),
    T("mc_state", "Состояние: клиент — экран, позиция, взгляд, хотбар, прицел; сервер — уровни и игроки.",
      {"instance": INST}),
    T("mc_input",
      "Ввод от лица игрока, шаги исполняются по тикам. Шаги: {\"look\":[yaw,pitch]}, {\"lookAt\":[x,y,z]}, "
      "{\"key\":\"use|attack|forward|back|left|right|jump|sneak|sprint|inventory|drop|swap|<key.name>\",\"ticks\":N} "
      "(ticks 0 = одиночный клик), {\"hold\":\"sneak\"} / {\"release\":\"sneak|all\"} — держать клавишу через "
      "следующие шаги (Shift+ПКМ), {\"hotbar\":0-8}, {\"wait\":N}, {\"chat\":\"...\"}, {\"command\":\"...\"}, "
      "{\"screen\":\"close\"}, {\"hud\":false}, {\"reload\":true} (F3+T — перечитать ресурсы), {\"view\":\"first|back|front\"} (камера F5).",
      {"instance": INST, "steps": {"type": "array", "items": {"type": "object"}}}, ["steps"]),
    T("mc_record",
      "Записать сцену: серия кадров каждые every_ticks тиков → GIF (путь в ответе, его можно отправить "
      "пользователю) + раскадровка одной картинкой (все кадры сеткой с номерами — видно движение). "
      "commands — серверные команды перед стартом, steps — ввод игрока одновременно с записью.",
      {"instance": INST, "frames": {"type": "number", "description": "1–200, по умолчанию 12"},
       "every_ticks": {"type": "number", "description": "по умолчанию 4 (5 кадров/с)"},
       "max_width": {"type": "number", "description": "ширина кадра GIF, по умолчанию 480"},
       "hide_hud": {"type": "boolean"}, "commands": {"type": "array", "items": {"type": "string"}},
       "steps": {"type": "array", "items": {"type": "object"}},
       "sheet_columns": {"type": "number"}}),
    T("mc_screen", "Открытый экран клиента: виджеты (текст, координаты) и слоты контейнера с предметами.",
      {"instance": INST, "all_slots": {"type": "boolean"}}),
    T("mc_click", "Клик в открытом экране: по тексту кнопки (text), индексу виджета (widget), слоту (slot) или x,y.",
      {"instance": INST, "text": {"type": "string"}, "widget": {"type": "number"}, "slot": {"type": "number"},
       "x": {"type": "number"}, "y": {"type": "number"}, "button": {"type": "number"}, "shift": {"type": "boolean"}}),
    T("mc_type", "Напечатать текст в открытый экран (поле ввода) и/или нажать клавишу (key: enter|escape|tab|...).",
      {"instance": INST, "text": {"type": "string"}, "key": {"type": "string"}}),
    T("mc_query",
      "Запрос к миру (сервер или одиночная игра): what=players | entities (near=<ник> или x,y,z,dim; radius; type; limit) "
      "| blocks (from:[x,y,z], to:[x,y,z], dim, include_air) | status.",
      {"instance": INST, "what": {"type": "string", "enum": ["players", "entities", "blocks", "status"]},
       "near": {"type": "string"}, "x": {"type": "number"}, "y": {"type": "number"}, "z": {"type": "number"},
       "dim": {"type": "string"}, "radius": {"type": "number"}, "type": {"type": "string"}, "limit": {"type": "number"},
       "from": {"type": "array"}, "to": {"type": "array"}, "include_air": {"type": "boolean"}}, ["what"]),
    T("mc_wait", "Подождать N тиков (серверных, если есть сервер, иначе клиентских).",
      {"instance": INST, "ticks": {"type": "number"}, "side": {"type": "string", "enum": ["server", "client"]}}),
    T("mc_chat", "Сообщения чата и панели, пришедшие клиенту (since — номер последнего увиденного).",
      {"instance": INST, "since": {"type": "number"}}),
    T("mc_logs",
      "Лог экземпляра или проекта. problems=true — только ошибки/предупреждения/стектрейсы без повторов и шума; "
      "grep — фильтр по регэкспу.",
      {"instance": INST, "project": PROJ, "lines": {"type": "number"}, "grep": {"type": "string"},
       "problems": {"type": "boolean"}}),
    T("mc_crash", "Выжимка последнего краш-репорта (описание, исключение, подозреваемые моды).",
      {"project": PROJ, "game_dir": {"type": "string"}}),
    T("mc_sources",
      "Подготовить mc-sources (декомпилированные MC+NeoForge нужной версии) в проекте: общая копия "
      "~/.mcdev/sources/<neo_version> + junction. По ним Grep-ом сверять API 26.x.",
      {"project": PROJ, "force": {"type": "boolean"}}),
    T("mc_agent", "Сырой вызов маршрута агента (path вида /server/wait, /client/state...) — запасной путь.",
      {"instance": INST, "path": {"type": "string"}, "body": {"type": "object"}}, ["path"]),
]


def text(obj):
    if isinstance(obj, str):
        return [{"type": "text", "text": obj}]
    return [{"type": "text", "text": json.dumps(obj, ensure_ascii=False, indent=1)}]


def has_server(inst):
    if inst["side"] == "server":
        return True
    try:
        return bool(agent(inst, "/ping", timeout=5).get("serverRunning"))
    except Exception:
        return False


def call_tool(name, a):
    if name == "mc_projects":
        res = []
        for n, d, p in find_projects():
            saves = os.path.join(d, "run", "saves")
            res.append({"folder": n, "mod_id": p.get("mod_id"), "neo": p.get("neo_version"),
                        "version": p.get("mod_version"),
                        "worlds": sorted(os.listdir(saves)) if os.path.isdir(saves) else [],
                        "mc_sources": os.path.isdir(os.path.join(d, "mc-sources"))})
        return text(res)

    if name == "mc_build":
        d = resolve_project(a.get("project"))
        code, out, secs = run_gradle(d, a.get("tasks") or ["build"], offline=a.get("offline", True))
        s = summarize_gradle(out, code == 0, d)
        s["seconds"] = round(secs, 1)
        libs = glob.glob(os.path.join(d, "build", "libs", "*.jar"))
        if code == 0 and libs:
            s["jars"] = [os.path.basename(x) for x in libs]
        return text(s)

    if name == "mc_launch":
        return text(launch(a))

    if name == "mc_instances":
        res = []
        for i in instances():
            try:
                i["ping"] = agent(i, "/ping", timeout=3)
            except Exception as e:
                i["ping"] = str(e)
            res.append(i)
        return text(res or "нет запущенных экземпляров")

    if name == "mc_stop":
        return text(stop(a))

    inst_needed = name not in ("mc_crash", "mc_sources") and not (name == "mc_logs" and a.get("project"))
    inst = get_instance(a.get("instance")) if inst_needed else None

    if name == "mc_command":
        cmds = a.get("commands") or ([a["command"]] if a.get("command") else [])
        if not cmds:
            raise ValueError("нужна command или commands")
        if not a.get("via_client") and has_server(inst):
            # В одиночной игре по умолчанию — от имени игрока клиента: иначе ~ ~ ~, @s, playsound и particle
            # исполняются в точке 0,0,0 мира («The sound is too far away»). as="" — от консоли.
            as_ = a.get("as", inst.get("label") if inst["side"] == "client" else None) or None
            if len(cmds) == 1:
                r = agent(inst, "/server/command", {"command": cmds[0].lstrip("/"), "as": as_}, timeout=60)
                return text(r)
            return text(agent(inst, "/server/commands", {"commands": [c.lstrip("/") for c in cmds], "as": as_}, timeout=120))
        return text([agent(inst, "/client/command", {"command": c}, timeout=30) for c in cmds])

    if name == "mc_screenshot":
        r = agent(inst, "/client/screenshot", {"hide_hud": a.get("hide_hud", False),
                                               "max_width": a.get("max_width", 960), "name": a.get("name")}, timeout=60)
        data = base64.b64encode(open(r["path"], "rb").read()).decode("ascii")
        st = r.get("state", {})
        brief = {k: st.get(k) for k in ("screen", "pos", "yaw", "pitch", "dim", "crosshair", "health") if st.get(k) is not None}
        return [{"type": "image", "data": data, "mimeType": "image/png"},
                {"type": "text", "text": f"{r['path']} ({r['width']}x{r['height']}) " + json.dumps(brief, ensure_ascii=False)}]

    if name == "mc_state":
        if inst["side"] == "client":
            return text(agent(inst, "/client/state"))
        return text({"status": agent(inst, "/server/status"), "players": agent(inst, "/server/players")})

    if name == "mc_input":
        return text(agent(inst, "/client/input", {"steps": a["steps"]}, timeout=600))

    if name == "mc_record":
        if a.get("commands"):
            cmds = [c.lstrip("/") for c in a["commands"]]
            if has_server(inst):
                agent(inst, "/server/commands", {"commands": cmds}, timeout=60)
            else:
                for c in cmds:
                    agent(inst, "/client/command", {"command": c, "wait_ms": 50}, timeout=30)
        frames, every = int(a.get("frames", 12)), int(a.get("every_ticks", 4))
        r = agent(inst, "/client/record", {"frames": frames, "every_ticks": every,
                                            "max_width": a.get("max_width", 480), "hide_hud": a.get("hide_hud", False),
                                            "steps": a.get("steps") or []},
                  timeout=frames * every / 20 * 4 + 60)
        return record_result(r, int(a.get("sheet_columns", 4)))

    if name == "mc_screen":
        return text(agent(inst, "/client/screen", {"all_slots": a.get("all_slots", False)}))

    if name == "mc_click":
        body = {k: a[k] for k in ("text", "widget", "slot", "x", "y", "button", "shift") if k in a}
        return text(agent(inst, "/client/click", body))

    if name == "mc_type":
        out = {}
        if a.get("text"):
            out["type"] = agent(inst, "/client/type", {"text": a["text"]})
        if a.get("key"):
            out["key"] = agent(inst, "/client/key", {"key": a["key"]})
        return text(out)

    if name == "mc_query":
        w = a["what"]
        body = {k: v for k, v in a.items() if k not in ("instance", "what")}
        return text(agent(inst, "/server/" + w, body, timeout=60))

    if name == "mc_wait":
        side = a.get("side") or ("server" if has_server(inst) else "client")
        t = a.get("ticks", 20)
        return text(agent(inst, f"/{side}/wait", {"ticks": t}, timeout=max(60, t / 5)))

    if name == "mc_chat":
        return text(agent(inst, "/client/chat", {"since": a.get("since", 0)}))

    if name == "mc_logs":
        gd = inst["gameDir"] if inst else os.path.join(resolve_project(a.get("project")), "run")
        path = log_path(gd)
        n = int(a.get("lines", 80))
        body = tail(path, 4000 if (a.get("problems") or a.get("grep")) else n)
        if a.get("grep"):
            rx = re.compile(a["grep"], re.I)
            body = "\n".join([l for l in body.splitlines() if rx.search(l)][-n:])
        if a.get("problems"):
            probs = extract_problems(body)
            return text({"log": path, "problems": probs or "проблем не найдено"})
        return text(f"== {path}\n{body}")

    if name == "mc_crash":
        gd = a.get("game_dir") or os.path.join(resolve_project(a.get("project")), "run")
        return text(crash_summary(gd) or f"краш-репортов в {gd}\\crash-reports нет")

    if name == "mc_sources":
        return text(setup_sources(a))

    if name == "mc_agent":
        return text(agent(inst, a["path"], a.get("body") or {}, timeout=300))

    raise ValueError(f"неизвестный инструмент {name}")


# ============================================================================ протокол MCP

def send(msg):
    sys.stdout.buffer.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def main():
    log("старт, plugin root:", PLUGIN_ROOT)
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        mid = msg.get("id")
        method = msg.get("method")
        if mid is None:
            continue  # уведомления (initialized, cancelled) — без ответа
        try:
            if method == "initialize":
                ver = (msg.get("params") or {}).get("protocolVersion", "2025-06-18")
                res = {"protocolVersion": ver, "capabilities": {"tools": {"listChanged": False}},
                       "serverInfo": {"name": "mcdev", "version": "1.0.0"},
                       "instructions": "Инструменты разработки модов Minecraft NeoForge 26.x: сборка, запуск "
                                       "клиента/сервера с dev-агентом, команды, скриншоты, ввод, GUI, логи. "
                                       "Подробный порядок работы — skill mc-live-test."}
                send({"jsonrpc": "2.0", "id": mid, "result": res})
            elif method == "tools/list":
                send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
            elif method == "tools/call":
                p = msg.get("params") or {}
                try:
                    content = call_tool(p.get("name"), p.get("arguments") or {})
                    send({"jsonrpc": "2.0", "id": mid, "result": {"content": content}})
                except Exception as e:
                    log(traceback.format_exc())
                    send({"jsonrpc": "2.0", "id": mid, "result": {
                        "content": text(f"Ошибка: {e}"), "isError": True}})
            elif method == "ping":
                send({"jsonrpc": "2.0", "id": mid, "result": {}})
            else:
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"нет метода {method}"}})
        except Exception as e:
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)}})


if __name__ == "__main__":
    main()
