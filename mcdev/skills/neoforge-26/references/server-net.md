# Сервер и сеть: игроки, пакеты, выделенный сервер (NeoForge 26.2)

## Главная ловушка выделенного сервера
- **`ServerLevel.players()` пуст после `/tp`** (2 → 0), хотя `p.level() == level` (coredetonation, vanillaextra).
  Все рассылки — по `server.getPlayerList().getPlayers()` с фильтром по уровню. `FX.spawn` из fxparticles рассылает
  по `level.players()` → на сервере использовать `FX.sendTo(player, ...)`. В одиночной игре не воспроизводится —
  ловится только мультиплеерным прогоном (`mc_launch side=server` + клиенты с `join=server`).
  Агент mcdev показывает оба счётчика в `mc_query what=status` (`levelPlayers` vs `playersByList`).
- Мёртвый игрок висит в `level.players()` до респавна — фильтровать `isAlive()`.

## Сеть (payload)
- Канал: `registrar("1").optional()` + `hasChannel` перед каждой отправкой → клиент без мода не отваливается.
- Клиентские классы в обработчике пакета — только в теле лямбды.
- Большие данные порциями (liftoff: 128 КБ, бюджет байт на игрока за тик).
- «Клиент готов»: сервер `connection.hasClientLoaded()` имеет ТАЙМАУТ 60 тиков (true и без клиента); надёжно — свой C2S
  после `ClientPacketListener.hasClientLoaded()` (soulbirth).
- `PlayerEvent.StartTracking` стреляет ПОСЛЕ пакета спавна — досылать данные в нём.
- Все исходящие пакеты игрока проходят `ServerCommonPacketListenerImpl.send(Packet, listener)`; бандлы —
  `ClientboundBundlePacket.subPackets()` (гост).
- Титры: `ClientboundSetTitlesAnimationPacket`, `ClientboundSetSubtitleTextPacket` (ДО title), `ClientboundSetTitleTextPacket`,
  `ClientboundSetActionBarTextPacket`, `ClientboundClearTitlesPacket(reset)`. Текст — `ComponentSerialization.CODEC`.
- Полоса босса: `new ServerBossEvent(UUID, Component, BossBarColor, BossBarOverlay)`, `addPlayer/removePlayer`.
- Чанк целиком клиентам: `new ClientboundLevelChunkWithLightPacket(chunk, light, null, null)` + `chunkMap.getPlayers(pos, false)`.

## Игроки, player-info, таб, подсказки
- Клиент НЕ спавнит сущность игрока без записи player info → порядок: player-info, потом сущность.
- `ClientboundPlayerInfoUpdatePacket` оба конструктора зашивают `listed=true`; для `listed=false` — AT на поле `entries`.
- Подсказки аргумента-игрока клиент строит ЛОКАЛЬНО из всех записей player-info — скрыть можно только удалив запись.
  Трюк «ADD → спавн → REMOVE одним бандлом» (миксин `ServerEntity.sendPairingData` HEAD/RETURN) (гост, cbentity).
- Меню Esc→социальные = `getOnlinePlayerIds()` + `seenPlayers` (не очищается).
- Статус сервера кэшируется 5 с — `server.invalidateStatus()`; в сэмпле — `NameAndId(UUID, String)`.
- Чат от имени NPC без подписи: `connection.sendDisguisedChatMessage(content, ChatType.bind(ChatType.CHAT, registryAccess, name))`.
- Профиль со скином: `server.services().profileResolver().fetchById/ByName` — в `Util.nonCriticalIoPool()`, результат через `server.execute`.

## FakePlayer / NPC
- NeoForge `FakePlayer(ServerLevel, GameProfile)`: неуязвим, `tick()` no-op (не подбирает предметы), права — из ops.
- `ServerLevel.addNewPlayer(p)` — в уровень и трекинг, НО не в `PlayerList` (нет в онлайне/статусе).
  Снятие — `removePlayerImmediately(p, RemovalReason.DISCARDED)`.
- Движение NPC рассылает ваниль (`ChunkMap.tick` → `ServerEntity.sendChanges()`): `setPos` + повороты + `setOnGround(true)`,
  шаг < 1 блока за тик. yaw на (dx,dz) = `atan2(dz,dx)*180/π − 90`.

## Мир
- Выделенный сервер засыпает без игроков: `pause-when-empty-seconds=0` (mcdev ставит сам).
- Огонь распространяется только рядом с игроками — gamerule `FIRE_SPREAD_RADIUS_AROUND_PLAYER` (-1 = везде).
- Жители генерируют сделки ЛЕНИВО (рядом игрок) — на headless-сервере `Offers` пуст даже у ванильных.
- `/place structure` требует загруженных чанков → `forceload`, в конце `forceload remove all`.
- Измерение по строке: `server.getLevel(ResourceKey.create(Registries.DIMENSION, Identifier.parse(s)))`.
- Точка возрождения — `server.getRespawnData()` → `RespawnData(globalPos, yaw, pitch)`.
- Статистика «уже играл»: `player.getStats().getValue(Stats.CUSTOM.get(Stats.LEAVE_GAME))`.
- `Level.setBlock` ≈ 4 мкс/блок; массово — секции напрямую (liftoff).

## Совместимость со сборкой модов сервера
- Серверные моды держать на той же версии NeoForge, что и сервер (часть модов, напр. `betterendisland`, требует ≥ 26.2.0.75).
- Проверка «встаёт ли в сборку»: `mc_launch side=server mods_from=<папка сервера>/mods`
  (свою старую копию мод из сборки mcdev пропустит сам) → `mc_logs problems=true`.
- Мягкие зависимости: классы чужого мода — только в `*Compat`, вызов после `ModList.isLoaded`, `LinkageError` → запасной путь.
