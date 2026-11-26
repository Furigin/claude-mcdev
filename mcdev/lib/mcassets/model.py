"""
JSON-ассеты Minecraft 26.2: определения предметов (items/*.json), модели предметов и блоков,
blockstates, sounds.json и lang — с учётом граблей, найденных в модах.

    from mcassets.model import Assets
    A = Assets(r"...\\src\\main\\resources", "mymod")
    A.simple_item("ruby")                               # items/ruby.json + models/item/ruby.json
    A.simple_item("ruby_sword", handheld=True)
    A.cube_block("ruby_block")                          # blockstate + модель блока + модель предмета
    A.block_model("lamp", [A.element([4,0,4],[12,10,12], "lamp")], textures={"lamp": "mymod:block/lamp"})
    A.sound("boom", subtitle=("Boom", "Бум"))
    A.lang({"item.mymod.ruby": ("Ruby", "Рубин")})
"""
import json
import os

FACES = ("north", "south", "east", "west", "up", "down")


class Assets:
    def __init__(self, resources_dir, ns):
        self.root = os.path.join(str(resources_dir), "assets", ns)
        self.ns = ns

    # ------------------------------------------------------------------ файлы

    def write(self, rel, obj, merge=False):
        path = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if merge and os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                old = json.load(f)
            old.update(obj)
            obj = old
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
        return path

    def id(self, path):
        return path if ":" in path else f"{self.ns}:{path}"

    # ------------------------------------------------------------------ предметы

    def item_definition(self, name, model=None, **extra):
        """
        assets/<ns>/items/<name>.json — ОБЯЗАТЕЛЬНО в 26.x, иначе предмет рисуется «битым».
        Какое определение рисовать, решает компонент minecraft:item_model (по умолчанию = id предмета).
        НЕ класть файлы в assets/minecraft/items — при нескольких модах побеждает последний.
        """
        obj = {"model": {"type": "minecraft:model", "model": self.id(model or f"item/{name}")}}
        obj.update(extra)
        return self.write(f"items/{name}.json", obj)

    def simple_item(self, name, texture=None, handheld=False, parent=None):
        self.write(f"models/item/{name}.json", {
            "parent": parent or ("minecraft:item/handheld" if handheld else "minecraft:item/generated"),
            "textures": {"layer0": self.id(texture or f"item/{name}")},
        })
        return self.item_definition(name)

    # ------------------------------------------------------------------ блоки

    def element(self, frm, to, texture, faces=FACES, uv=None, rotation=None, cull=False, tint=None, emissive=None):
        """
        Элемент модели блока. ⚠️ uv пишется ЯВНО у каждой грани: без него Minecraft вырезает кусок
        текстуры по размеру элемента, и на тонких деталях видны случайные пиксели (урок кальяна hazygarden).
        UV за пределами 0..16 26.2 не бейкает.
        """
        tex = texture if texture.startswith("#") else f"#{texture}"
        fs = {}
        for f in faces:
            face = {"texture": tex, "uv": list(uv or (uv_for(frm, to, f)))}
            if cull:
                face["cullface"] = f
            if tint is not None:
                face["tintindex"] = tint
            fs[f] = face
        el = {"from": list(frm), "to": list(to), "faces": fs}
        if rotation:
            el["rotation"] = rotation  # {"origin":[8,8,8],"axis":"y","angle":22.5}
        if emissive:
            el["light_emission"] = emissive
        return el

    def block_model(self, name, elements, textures, parent="minecraft:block/block", particle=None, ao=True):
        tx = {k: self.id(v) for k, v in textures.items()}
        tx["particle"] = self.id(particle) if particle else next(iter(tx.values()))
        obj = {"parent": parent, "textures": tx, "elements": elements}
        if not ao:
            obj["ambientocclusion"] = False
        return self.write(f"models/block/{name}.json", obj)

    def cube_block(self, name, all=None, side=None, top=None, bottom=None, item=True):
        if side or top:
            self.write(f"models/block/{name}.json", {
                "parent": "minecraft:block/cube_bottom_top",
                "textures": {"side": self.id(side or f"block/{name}"), "top": self.id(top or f"block/{name}_top"),
                             "bottom": self.id(bottom or top or f"block/{name}_top")}})
        else:
            self.write(f"models/block/{name}.json", {
                "parent": "minecraft:block/cube_all", "textures": {"all": self.id(all or f"block/{name}")}})
        self.blockstate(name)
        if item:
            self.block_item(name)

    def blockstate(self, name, variants=None, facing=False):
        """variants — готовый словарь; facing=True — 4 поворота по horizontal facing."""
        if variants is None:
            if facing:
                rot = {"north": 0, "east": 90, "south": 180, "west": 270}
                variants = {f"facing={k}": {"model": self.id(f"block/{name}"), **({"y": v} if v else {})}
                            for k, v in rot.items()}
            else:
                variants = {"": {"model": self.id(f"block/{name}")}}
        return self.write(f"blockstates/{name}.json", {"variants": variants})

    def block_item(self, name, model=None):
        return self.item_definition(name, model=model or f"block/{name}")

    # ------------------------------------------------------------------ звук и тексты

    def sound(self, name, files=None, subtitle=None, stream=False, category_note=None):
        """Дописать событие в sounds.json (слиянием). subtitle=(en, ru) — ещё и перевод субтитра."""
        entry = {"sounds": [{"name": self.id(f), **({"stream": True} if stream else {})}
                            for f in (files or [name])]}
        if subtitle:
            key = f"subtitles.{self.ns}.{name}"
            entry["subtitle"] = key
            self.lang({key: subtitle})
        return self.write("sounds.json", {name: entry}, merge=True)

    def lang(self, entries):
        """entries: {ключ: (en, ru)} или {ключ: "одинаково"} — слиянием в en_us.json и ru_ru.json."""
        en, ru = {}, {}
        for k, v in entries.items():
            if isinstance(v, (tuple, list)):
                en[k], ru[k] = v[0], v[1]
            else:
                en[k] = ru[k] = v
        self.write("lang/en_us.json", en, merge=True)
        self.write("lang/ru_ru.json", ru, merge=True)


def uv_for(frm, to, face):
    """UV по проекции элемента на грань (как делает Blockbench «auto UV»), в пределах 0..16."""
    x0, y0, z0 = frm
    x1, y1, z1 = to
    if face in ("north", "south"):
        u = (16 - x1, 16 - x0) if face == "north" else (x0, x1)
        v = (16 - y1, 16 - y0)
    elif face in ("east", "west"):
        u = (16 - z1, 16 - z0) if face == "east" else (z0, z1)
        v = (16 - y1, 16 - y0)
    else:
        u = (x0, x1)
        v = (z0, z1) if face == "up" else (16 - z1, 16 - z0)
    clamp = lambda a: max(0.0, min(16.0, float(a)))
    return [clamp(u[0]), clamp(v[0]), clamp(u[1]), clamp(v[1])]
