---
name: neoforge-26
description: Выверенные API и грабли Minecraft 26.x / NeoForge 26.2 (Java 25, ModDevGradle), собранные с ~20 реальных модов. Использовать ПЕРЕД написанием или правкой любого кода мода NeoForge 26.x — регистрация, предметы, блоки, сущности, рендер, HUD, GUI, сеть, команды, датапаки, сборка — и когда что-то «не работает, хотя должно».
---

# NeoForge 26.2 — что уже выверено и где грабли

Знания модели устарели: обучение на 1.20–1.21, а в 26.x API сильно переименован и перестроен
(рендер — извлечение состояния + отложенная отправка, GUI — extract-модель, права — PermissionCheck,
датапаки — единственное число папок, торговля и тримы — data-driven).

## Правило №1: не писать API по памяти

1. Сначала — справочник ниже и файлы `references/` (там только проверенное живьём или по исходникам).
2. Потом — исходники нужной версии: папка `mc-sources/` в проекте (Grep-тулом; **Glob по
   кириллическим путям не работает** — только Grep/Bash). Нет папки — инструмент `mc_sources`
   плагина mcdev (распакует sources-jar в `~/.mcdev/sources/<neo_version>` и сделает junction).
   События NeoForge извлечены не всегда — сомнения снимает компилятор (`mc_build` с `compileJava`).
3. Длинная разведка по исходникам — отдать агенту `mc-api-scout` (он вернёт точные сигнатуры,
   не засоряя контекст).
4. Нашёл новое на живом прогоне — дописать в CLAUDE.md проекта (раздел «Выверено»/«Грабли»),
   а общеполезное — в `references/` этого скилла.

## Самое частое (держать в голове всегда)

- `ResourceLocation` → **`Identifier`**; `ResourceKey.location()` → **`identifier()`**;
  `ResourceLocationArgument` → `IdentifierArgument`; `EntityType.X` → **`EntityTypes.X`**.
- Права: `Commands.hasPermission(new PermissionCheck.Require(Permissions.COMMANDS_GAMEMASTER))`
  (бывший уровень 2); у игрока — `player.permissions().hasPermission(...)`. `hasPermission(int)` нет.
- `Level.isClientSide()` — метод; `level.getRandom()`; сервер у игрока — `player.level().getServer()`.
- Имя игрока `getPlainTextName()`; `GameProfile` — record (`.id() .name()`).
- Экран: `mc.gui.screen()` / `mc.gui.setScreen(...)` (не `mc.setScreen`). HUD скрыт — `mc.gui.hud.isHidden()/toggle()` (флага `options.hideGui` нет).
- Сообщение над хотбаром — `ServerPlayer#sendOverlayMessage(Component)` (`displayClientMessage` нет).
- `new ItemStack(...)` в статическом инициализаторе → «Components not bound yet». Только лениво.
- Предметы регистрировать через `DeferredRegister.Items#registerItem` (у Properties обязан быть id).
- `@EventBusSubscriber` без `bus` — шина выбирается по типу события.
- Сохранение сущности: `addAdditionalSaveData(ValueOutput)` / `readAdditionalSaveData(ValueInput)`
  (`putFloat`, `getFloatOr`, `getStringOr`…), не CompoundTag.
- Урон: `entity.hurtServer(ServerLevel, DamageSource, float)`; типы урона — датапак `data/<ns>/damage_type/`.
- **`ServerLevel.players()` бывает ПУСТ на выделенном сервере после `/tp`** — рассылки делать по
  `server.getPlayerList().getPlayers()` с фильтром `p.level() == level`. В одиночке не видно.
- Игрок в `level.players()` может быть мёртв — фильтровать `isAlive()`.
- Отказ `use()` предмета — `InteractionResult.CONSUME`, не `FAIL`: FAIL не прерывает перебор рук,
  и срабатывает вторая рука (боезапас вставал в мир блоком).
- Блок: `useItemOn` зовётся ВСЕГДА (даже с пустой рукой); `useWithoutItem` — только если
  `useItemOn` вернул `TRY_WITH_EMPTY_HAND`.
- Рендер ОТЛОЖЕННЫЙ: `submitModel(...)` только кладёт заявку, `setupAnim(state)` зовётся позже —
  всё, что двигает части, обязано лежать в render state; переключать `part.visible` между
  двумя submit бесполезно.
- Аргумент команды `StringArgumentType.word()` не принимает `:` — для id брать `IdentifierArgument`/`ResourceArgument`.
- Каталоги реестров в data — в **единственном числе**: `recipe/`, `loot_table/`, `tags/item/`, `tags/block/`, `trim_material/`, `enchantment/`.
- `gradle.properties` читается как ISO-8859-1 — кириллицу в значениях писать `\uXXXX`.
- Канал сети делать ОПЦИОНАЛЬНЫМ (`registrar("1").optional()`) и проверять `hasChannel` перед отправкой.
- `run/config/<мод>.json` переживает прогоны и ПЕРЕКРЫВАЕТ новые умолчания — после смены умолчаний удалять.

## Справочник по темам (читать нужный файл целиком перед работой в этой области)

| Тема | Файл |
|---|---|
| Реестры, предметы, блоки, компоненты, сущности, урон, команды, сохранение, SavedData, attachments, конфиги | `references/core.md` |
| Рендер сущностей/предметов/блоков, модели, HUD, GUI-экраны, камера, частицы, звук, шейдеры, клавиши | `references/client.md` |
| Сеть, выделенный сервер, игроки, player-info, чат, статус, FakePlayer, мир и чанки | `references/server-net.md` |
| Датапаки: зачарования, тримы, лут-модификаторы, торговля, рецепты, продвижения, теги, pack.mcmeta | `references/data.md` |
| Сборка: ModDevGradle, Java 25, UTF-8, кириллица в путях, offline, jarJar, JUnit, mc-sources | `references/build.md` |
| Автопрогоны и тестовые миры: ловушки, на которых уже теряли часы | `references/testing.md` |

Имена в скобках в справочниках — моды автора плагина, на которых приём выверен; их кода в плагине нет.
