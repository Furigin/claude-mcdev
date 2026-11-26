---
name: mc-assets
description: Генерация ассетов мода Minecraft 26.2 кодом — текстуры предметов/блоков (пиксель-арт из ASCII-сетки, шум, контур, тонировка масок), модели и определения предметов (items/*.json), модели блоков с явными UV, blockstates, звуки (синтез numpy → OGG), sounds.json и переводы. Использовать, когда моду нужны текстуры, иконки, звуки или JSON-модели, а готовых файлов от пользователя нет (или нужны заглушки/варианты).
---

# Ассеты мода кодом — библиотека `mcassets`

Библиотека: `lib/mcassets` в корне плагина — две папки вверх от базовой папки этого скилла
(`<base>/../../lib`). Нужны Pillow, numpy, soundfile (`pip install pillow numpy soundfile`).
Генератор ассетов живёт в проекте — `tools/gen_assets.py` (перезапускаемый: правка → перегенерация):

```python
import os, sys
sys.path.insert(0, r"<корень плагина>/lib")  # подставить реальный путь: <base>/../../lib
from mcassets.texture import *
from mcassets.sound import *
from mcassets.model import Assets

RES = os.path.join(os.path.dirname(__file__), "..", "src", "main", "resources")
A = Assets(RES, "<modid>")
T = os.path.join(RES, "assets", "<modid>", "textures")
```

## Порядок
1. **Текстура** → `save(img, T/"item/x.png")`, сразу `preview([...], out="tools/preview.png")` и **посмотреть
   Read-тулом** (картинка видна). Не устраивает — править сетку/палитру и повторить.
2. **JSON**: `A.simple_item("x")` / `A.simple_item("sword", handheld=True)` / `A.cube_block("x")` /
   `A.block_model(...)` + `A.blockstate(...)` + `A.block_item(...)`; переводы `A.lang({"item.<ns>.x": ("X", "Икс")})`.
3. **Звук** → `save_ogg(x, RES/"assets/<ns>/sounds/x.ogg")` + `A.sound("x", subtitle=("En", "Ру"))`;
   для прослушивания пользователем — `save_wav` и отправить файл.
4. **В игре**: `mc_build` → `mc_launch` → `mc_command ["give ...", "setblock ...", "playsound <ns>:x master @s"]`
   → `mc_screenshot` (для анимаций — `mc_record`). «Логи без ошибок» НЕ доказывают, что текстура видна.
   Битая модель → в логе `Unable to bake item model: '<id предмета>'` (`mc_logs {grep:"bake|missing|texture"}`).

## Пиксель-арт, как в ванили
- 16×16 для предметов и блоков; 3–5 оттенков на материал (`ramp(base)`), свет сверху-слева, тёмный контур
  у предметов (`outline`), у блоков контура нет — шум `noise_fill` + детали, бесшовность по краям.
- Грань сущности в игре темнее текстуры (~0.45 от цвета) — текстуры сущностей делать светлее.
- Варианты цвета — `palette_swap`/`tint` от одной серой маски (как палитры тримов 224…0).
- ASCII-спрайт: символ = цвет палитры, `.` = прозрачно; `offset` для центровки на холсте.

## Модели 26.2 (грабли уже учтены в `model.py`)
- `assets/<ns>/items/<id>.json` обязателен для каждого предмета (`{"model":{"type":"minecraft:model",...}}`).
- НЕ класть файлы в `assets/minecraft/items/` — перетрёт другой мод.
- У каждой грани элемента явный `"uv"` (иначе на тонких деталях мусорные пиксели); UV только в 0..16.
- Модель блока открывается в Blockbench как Java Block Model — туда можно отдать пользователю «дорисовать».
  Модели сущностей (`LayerDefinition`) → Blockbench: `arrival/tools/to_bbmodel.py` (box UV, текстура вшита base64).

## Звук
- Моно (иначе нет позиционирования), пик 0.7 (Vorbis перехлёстывает), бесшовные циклы — `rumble_loop`/`loop_crossfade`.
- Заготовки: `impact`, `whoosh`, `zap`, `chime`, `pop`, `rumble_loop`; сборка — `mix`, `concat`, `echo`, `env`,
  `decay`, фильтры `lowpass/highpass/bandpass` (FFT, scipy не нужен).
- Длинная музыка/эмбиент — `A.sound(..., stream=True)`.

## Когда НЕ генерировать
Если пользователь дал референс/готовые файлы — брать их (он ценит свои пиксель-арт референсы: модели бочки,
кальяна, рогатки переделывались по ним). Сгенерированное — заглушка или первый вариант на выбор, так и сказать.
Чужие ассеты — только с совместимой лицензией (MIT/CC0/LGPL — текст в `META-INF/licenses/`), ARR — только приватно.
