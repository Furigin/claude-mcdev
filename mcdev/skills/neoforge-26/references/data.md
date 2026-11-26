# Датапаки и data-driven системы 26.2

Каталоги в `data/<ns>/` — в ЕДИНСТВЕННОМ числе: `recipe/`, `loot_table/`, `advancement/`, `enchantment/`,
`trim_material/`, `trim_pattern/`, `damage_type/`, `tags/item/`, `tags/block/`, `tags/damage_type/`.
Ванильные эталоны JSON — в `mc-sources/data/minecraft/...` (грепать там, а не вспоминать).

## pack.mcmeta
- При `pack_format` > 81 ОБЯЗАТЕЛЬНЫ `min_format` и `max_format` (массивы), иначе «Error reading pack metadata» (шаблоны).

## Зачарования (enchantment/*.json)
- Поля: `description`, `effects` (компонент → список), `slots`, `supported_items` (`#minecraft:enchantable/*`), `weight`,
  `max_level`, `min_cost`/`max_cost` ({base, per_level_above_first}), `anvil_cost`, `exclusive_set`.
- Компоненты (`EnchantmentEffectComponents`): `damage_protection`, `damage_immunity`, `damage`, `knockback`, `item_damage`,
  `location_changed`, `tick`, `fishing_time_reduction`, `attributes`, ... Value-эффекты `add/multiply/set/...`.
- Проклятие = в теге `#minecraft:curse`. Условный атрибут: `location_changed` → `attribute` с `requirements`.
- Числа из конфига на живом сервере: генерировать рантайм-датапак + `reloadResources()` (чары).

## Тримы
- `TrimMaterial = record(MaterialAssetGroup assets, Component description)`; предмет даёт материал `Item.Properties.trimMaterial(key)`,
  слиток — в `#minecraft:trim_materials`. Палитра `assets/<ns>/textures/trims/color_palettes/<name>.png` (8×1).
- `TrimPattern = record(Identifier assetId, Component description, boolean decal)`; узор вшит в рецепт `smithing_trim`.
- `SmithingTrimRecipe.applyTrim` ставит `minecraft:trim` на ЛЮБОЙ base — ограничение только ингредиентом рецепта.
- Текстуры отделки брони: `textures/trims/entity/{humanoid,humanoid_leggings}/<узор>.png` — атлас сканирует все неймспейсы.
- Экипировка (короны и т.п.): `equipment/<имя>.json` + `textures/entity/equipment/humanoid/<имя>.png` в СВОЁМ неймспейсе.

## Лут
- Лут-модификаторы: всё из `data/<ns>/loot_modifiers/` грузится само, список `global_loot_modifiers.json` НЕ нужен.
  `neoforge:add_table` ДОБАВЛЯЕТ поверх (ванильная добыча не страдает); условие
  `{"condition":"neoforge:loot_table_id","loot_table_id":"..."}`; шанс — `minecraft:random_chance`.
- Проверяя `loot spawn` на сервере — ставить пол, иначе предметы падают из радиуса.

## Торговля
- `VillagerTradesEvent` в 26.2 НЕТ. Реестры `villager_trade` и `trade_set`; `trade_set` ссылается на ТЕГ
  (`#minecraft:toolsmith/level_4`), теги мержатся → свои сделки без переопределения ванильных файлов.
  Поля: `gives`, `wants`, `additional_wants`, `max_uses`, `xp`, `reputation_discount`. Путь в NBT жителя — `Offers.Recipes`.

## Рецепты
- `Recipe.assemble(RecipeInput)`, `Recipe.display()`; у клиента в 26.2 нет полных рецептов — раскладку строит сервер
  (`RecipeDisplay`/`SlotDisplay`, `resolveForFirstStack` + `SlotDisplayContext.fromLevel`) (blueprints).
- Спецрецепт, сохраняющий компоненты (чары, имя): `CustomRecipe` + копия исходного стака (шаблоны `RemoveTrimRecipe`).
- Условный рецепт: `"neoforge:conditions": [{"type":"neoforge:mod_loaded","modid":"..."}]`.
- Рецепт кузнечного стола без шаблона: `SimpleSmithingRecipe`, `templateIngredient()` = empty.

## Типы урона, теги урона
- `data/<ns>/damage_type/<id>.json`; теги в `data/minecraft/tags/damage_type/` (напр. `bypasses_armor`).
- Теги: `is_lightning`, `is_fire` (вкл. лаву), `is_fall`, `is_freezing`, `is_drowning`, `is_explosion`.

## Испытательный спавнер (арена)
- Конфиг `trial_spawner` по NBT (`normal_config`/`ominous_config` = id из реестра, `target_cooldown_length`,
  `required_player_range`) через `loadWithComponents`. Видит игрока только по прямой (`ClipContext.Block.VISUAL`).
  Дурное знамение из прошлого прогона делает спавнер зловещим — в тесте `effect clear` (vanillaextra).

## Проверки датапаком без GUI (шаблоны, balllightning)
- Функция в теге `minecraft:tick` + `/say МЕТКА` — вывод попадает в лог, проверки грепаются.
- События ловить ЗАЩЁЛКАМИ (scoreboard взводится в любом тике окна), а не проверкой в один тик.
- `distance` в селекторе без `at` меряется от начала координат — писать `as @p at @s`.
- `load.mcfunction` должен ОБНУЛЯТЬ счётчики: они сохраняются в мире, и повторный прогон молча не срабатывает.
