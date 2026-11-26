# Ядро: реестры, предметы, блоки, сущности, команды, данные (NeoForge 26.2)

Источник в скобках — мод автора плагина, где это выверено (кода этих модов в плагине нет).

## Регистрация
- Предметы: `DeferredRegister.createItems(MODID).registerItem(name, factory, propsOp)` — Properties
  обязаны получить id, поэтому только так (slingshot, vanillaextra).
- Сущности: `DeferredRegister.createEntities(MODID).registerEntityType(name, Ctor::new, MobCategory, builder -> ...)` (balllightning).
  Порядок RegisterEvent: ENTITY_TYPE раньше ITEM → яйцо может брать тип в `Item.Properties.spawnEgg(type)` (vanillaextra).
- Атрибуты мобов — `EntityAttributeCreationEvent.put` (mod bus). Значения из конфига в атрибуты — в `finalizeSpawn`,
  атрибуты по умолчанию регистрируются раньше чтения конфига (vanillaextra).
- Вкладки креатива — `BuildCreativeModeTabContentsEvent`; `insertAfter` бросает IAE, если соседа нет → fallback `accept`.
  `CreativeModeTab.builder()` — перегрузка NeoForge без аргументов (blueprints).
- Data-компоненты: `DeferredRegister.createDataComponents`, `registerComponentType(name, b -> b.persistent(codec))`;
  `persistent` нужен, чтобы метка сохранялась и доходила до клиента (weaponskins). Для синхронизации — `networkSynchronized`.
- `PatchedDataComponentMap.set(type, value)`: значение, равное прототипу, УДАЛЯЕТ запись из патча. «Вернуть родное»
  = `set(ITEM_MODEL, stack.getPrototype().get(ITEM_MODEL))`, а не `remove()` (weaponskins).
- `RecipeSerializer` — `record(MapCodec, StreamCodec)`, через `DeferredRegister.create(Registries.RECIPE_SERIALIZER, ...)`.
- Константы: `EntityTypes.LIGHTNING_BOLT` (класс EntityTypes), `Items.DYE.pick(DyeColor)` для красителей.

## Предметы
- Удержание как лук: `use()` → `startUsingItem`, каждый тик `onUseTick`, отпускание `releaseUsing`.
  `ItemUseAnimation.BOW` даёт и позу в 3-м лице, и оттягивание в 1-м (slingshot).
- Прервать с сервера: `releaseUsingItem()` (= отпустили ПКМ) или `stopUsingItem()` (без эффекта).
- `Item.appendHoverText(stack, TooltipContext, TooltipDisplay, Consumer<Component>, TooltipFlag)` — deprecated, но работает.
  Подсказки на клиенте — `ItemTooltipEvent` (игровая шина).
- Инструменты: `ToolMaterial` — record(incorrectBlocksForDrops, durability, speed, attackDamageBonus, enchantmentValue, repairItems);
  `Item.Properties.pickaxe(mat, dmg, speed)`, `.sword(...)`; лопата/топор/мотыга — `ShovelItem/AxeItem/HoeItem` (розовая).
- Броня: `ArmorMaterial` record(..., `ResourceKey<EquipmentAsset> assetId`); `Item.Properties.humanoidArmor(material, ArmorType.X)`.
- Уровень добычи — теги (`BlockTags.INCORRECT_FOR_IRON_TOOL`). Поведение/чары каскадятся из базовых тегов
  `#minecraft:swords|pickaxes|axes|shovels|hoes`, `#head_armor|chest_armor|leg_armor|foot_armor`.
- Горение в лаве — по умолчанию; не звать `.fireResistant()`.
- Достижения кодом: критерий `minecraft:impossible` + `server.getAdvancements().get(id)` →
  `player.getAdvancements().award(holder, "done")` (slingshot).
- Кузнечный шаблон: `SmithingTemplateItem` публичный, конструктор `(appliesTo, ingredients, baseSlotDescription,
  additionsSlotDescription, baseSlotEmptyIcons, additionalSlotEmptyIcons, Properties)`; ванильные `EMPTY_SLOT_*` приватные (шаблоны).

## Блоки
- `useItemOn` вызывается ВСЕГДА (и с пустой рукой); `useWithoutItem` — только после `TRY_WITH_EMPTY_HAND` (нарко).
- Реакция блока на снаряд — `state.onProjectileHit(level, state, hit, projectile)`; если `onHit` переопределён — звать самим.
  Горшок/хорус ещё требуют тег `#minecraft:impact_projectiles` (slingshot).
- У кнопок нет коллизии: `ClipContext.Block.COLLIDER` их не видит (slingshot).
- Ломать от имени игрока: `CommonHooks.fireBlockBreak(level, player.gameMode(), player, pos, state).isCanceled()`,
  потом `level.destroyBlock(pos, true, entity)` (slingshot). Событие ломания — `BreakBlockEvent`; при отмене на сервере
  `setNotifyClient(true)` (нерушимая область).
- Дверь: `DoorBlock.setOpen(...)` нижней половины + ручная синхронизация верхней `setBlock(pos.above(), ...OPEN..., 10)` (cbentity).
- Сундук анимацией: `level.blockEvent(pos, chestBlock, 1, open?1:0)` + звук `getOpenChestSound()` (cbentity).
- Динамический свет от сущности — `Blocks.LIGHT` с `UPDATE_CLIENTS`, только в воздух, снимать только свой, позицию в NBT (slingshot).
- Взрыв без поломки: `level.explode(entity, null, null, x, y, z, r, false, Level.ExplosionInteraction.NONE)`.
  Пакет взрыва уходит только игрокам ближе 64 блоков (coredetonation).
- Падающий блок: `FallingBlockEntity.fall(level, pos, state)` сам снимает блок.
- Громоотвод — тег `BlockTags.LIGHTNING_RODS` (окисляемые варианты); поджиг — `state.isFlammable(level, pos, dir)`,
  огонь `BaseFireBlock.getState(level, pos)` (balllightning).
- Лёд руками: `IceBlock.meltsInto()`; испарение — `environmentAttributes().getValue(EnvironmentAttributes.WATER_EVAPORATES, pos)`.
- Жидкость: `FluidType` (`NeoForgeRegistries.Keys.FLUID_TYPES`) + `BaseFlowingFluid.Source/Flowing` + `LiquidBlock`;
  не растекаться — пустой `FlowingFluid.tick(...)`, `canBeReplacedWith → false`; урон как лава — `Fluid.entityInside(...)`
  с `InsideBlockEffectApplier` (coredetonation). Текстуры жидкости — см. client.md.
- Утяжелённая плита перепроверяет силу только по своему тику → `level.scheduleTick(platePos, block, 1)` (vanillaextra).
- Модель блока: тонким элементам писать явный `"uv": [0,0,16,16]`, иначе на гранях случайные пиксели (нарко).
  26.2 не бейкает UV за пределами текстуры («Cannot compute translucency out of bounds») (weaponskins).

## Сущности
- `hurtServer(ServerLevel, DamageSource, float)` абстрактный; `isPickable()` — можно ли ударить;
  `canBeCollidedWith(Entity)` — твёрдость; `remove(RemovalReason)` — единая точка всех удалений (arrival, slingshot).
- Снаряд: `ThrowableItemProjectile` сам синхронизирует ItemStack; переопределять `getDefaultGravity()`, `getAirDrag()`,
  `getDimensions(Pose)`, `shouldRenderAtSqrDistance` (иначе не виден первые 2 тика ближе 3.5 блока) (slingshot).
- Урон: `server.damageSources().source(ResourceKey<DamageType>, projectile, owner)`; отброс
  `LivingEntity#knockback(power, xd, zd, DamageSource, float)`.
- Коллизии для ручного движения: `level.noBlockCollision(this, box)`, НЕ `noCollision` (тот учитывает сущности,
  при source=null и саму себя — погоня стояла на месте) (balllightning).
- Ручное движение (`noPhysics` + `noGravity`, `setPos` каждый тик) — если сцена должна прийти РОВНО в точку (arrival).
- `/summon` с NBT НЕ вызывает `finalizeSpawn` (vanillaextra). У моба с NoAI не идёт `customServerAiStep`.
- Отмена смерти: `LivingDeathEvent` (зовётся в начале `die()`) (vanillaextra). Урон входящий — `LivingIncomingDamageEvent`.
- Стрижка (NeoForge `IShearable.onSheared`): внутри не звать `dropAllDeathLoot` — ломает перехват дропа, NPE (vanillaextra).
- Спавн мобов: `LevelEvent.PotentialSpawns` (`addSpawnerData(new Weighted<>(SpawnerData, w))`, спрашивается на каждую попытку);
  правила — `RegisterSpawnPlacementsEvent.register(type, placement, heightmap, pred, REPLACE)`.
- Крит игрока — `CriticalHitEvent` (до урона). Щит — `LivingShieldBlockEvent`.
- Крипер: `Creeper.thunderHit(ServerLevel, LightningBolt)`; визуальная молния — `LightningBolt.setVisualOnly(true)`.
- Манекен/аватар — наследник `Avatar`, `getProfile()` не null (vanillaextra).
- `Player.shouldBeSaved()==false` у фейка → не дублируется при рестарте (cbentity).
- Телепорт: `teleportTo(ServerLevel, x, y, z, Set<Relative>, yRot, xRot, resetCamera)` + `connection.resetPosition()`;
  yaw 0 = юг (+Z), 180 = север. После `/tp` в воздух в творческом игрок ПАДАЕТ — включать `getAbilities().flying`.
- Поиск сущности во всех мирах — `ServerLevel.getEntityInAnyDimension(uuid)`.

## Команды
- `RegisterCommandsEvent`; права — `Commands.hasPermission(new PermissionCheck.Require(Permissions.COMMANDS_GAMEMASTER))`.
- Из кода: `server.getCommands().performPrefixedCommand(source, cmd)` (сам срезает `/`); источник
  `server.createCommandSourceStack().withSource(CommandSource)` (свой получатель ответов) `.withEntity/.withPosition/
  .withRotation/.withLevel`. Результат — `.withCallback((success, value) -> ...)`.
- Селекторы из строки: `EntityArgument.entities().parse(new StringReader(s))` → `findEntities(source)`;
  несколько в строке — парсер съедает ровно один.
- Одноимённые корни команд Brigadier СЛИВАЕТ (корень `/cutscene` занят Кинокамерой → `/director`).
- Предмет в аргументе: `item[minecraft:trim={...}]` — без кавычек и через `=`; `"minecraft:trim":{...}` — только в NBT.
- В 26.2 команды `extinguish` нет; `/time query daytime` не работает (таймлайны); неизвестная команда ломает загрузку
  всей mcfunction.
- Игрок в одиночном мире НЕ оператор — права редакторов проверять по сессии/источнику команды (cutscenedirector).

## Сохранение и данные
- SavedData: `new SavedDataType<>(id, Ctor::new, CODEC)`, `server.getDataStorage().computeIfAbsent(TYPE)`.
  Лежит в `<мир>/dimensions/minecraft/overworld/data/<ns>/` (не в `<мир>/data`) (soulbirth).
- Attachment на блок-сущности с `.sync(...)`: клиенту уходит при загрузке чанка и после `sendBlockUpdated`;
  `AttachmentSyncHandler.read()` зовётся и при начальной синхронизации — удобный крючок «данные пришли» (membraneplus).
- Невидимая стойка pickable (ПКМ/ЛКМ доходят), но `ArmorStand.hurtServer` отбрасывает удар при `invisible` (membraneplus).
- Attachments на игроке: `serialize` + `copyOnDeath` + sync владельцу; менять через `setData`, иначе не синкнется (blueprints).
- Enum, уходящий в файл/сеть по номеру — новые значения только В КОНЕЦ (arrival: OMEN=7).
- `ServerLevel.setChunkForced(cx, cz, bool)` сохраняется в мире — снимать обязательно. `level.getHeight(Heightmap.Types, x, z)`
  безопасен для незагруженного чанка (вернёт minY). Синхронная загрузка — `level.getChunk(cx, cz)`.
- `ServerLevel.getBlockEntity` не с серверного потока → всегда null (vanillaextra).

## Конфиги (общий стиль)
- Gson-POJO `config/<мод>.json`: отсутствующее поле = умолчание из инициализатора; после чтения файл переписывается
  и мигрируется по `config_version`; `/мод reload`. Всё числовое — в конфиг.
- Gson 2.14: `JsonReader.setStrictness(Strictness.LENIENT)` — комментарии `//` в JSON.
- Ники — без учёта регистра; индекс по нику в нижнем регистре, если зовётся каждый тик.
- Писать на диск отложенно (`markDirty` + flush раз в N секунд и на остановке), не посреди тика.

## Сравнения со старыми версиями, которые путают
- `VillagerTradesEvent` в 26.2 НЕТ — торговля data-driven (data.md).
- `IClientFluidTypeExtensions` больше не даёт текстуры жидкости (client.md).
- `displayTest` удалён из mods.toml; серверный мод без каналов совместим с ванильным клиентом сам.
