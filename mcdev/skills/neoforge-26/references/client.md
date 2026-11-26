# Клиент: рендер, модели, HUD, GUI, камера, частицы, звук (NeoForge 26.2)

Клиентские классы — только в `client/` и в `@Mod(dist = Dist.CLIENT)` / `@EventBusSubscriber(value = Dist.CLIENT)`;
из общих классов ссылаться на них можно лишь в теле лямбды-обработчика пакета. Проверка: `javap` по классам вне
`client/` — ссылки на `client.*` допустимы только в `lambda$...`.

## Рендер сущностей (двухшаговый, отложенный)
- `createRenderState()` → `extractRenderState(entity, state, partialTick)` → `submit(state, pose, SubmitNodeCollector, camera)`.
- `collector.submitModel(model, state, pose, RenderType, light, overlay, tint, sprite, outline, crumbling)` только
  КЛАДЁТ заявку; `Model.setupAnim(state)` зовётся ПОЗЖЕ (`ModelFeatureRenderer`). Значит: всё, что двигает части, —
  в render state; переключать `part.visible` между двумя submit бесполезно (сработает последнее значение). Светящиеся
  детали — отдельными текстурами/слоями, как ванильный `EyesLayer` (arrival).
- Модель без реестра слоёв: `LayerDefinition.create(mesh, w, h).bakeRoot()` можно звать в любой момент →
  перечитываемая модель из JSON (arrival `client/CapsuleShape`).
- Развёртка кубика (`ModelPart.Cube`): регион `2*(w+d)` × `d+h`; down `(u+d, v)`, up `(u+d+w, v)`, west `(u, v+d)`,
  north `(u+d, v+d)`, east `(u+d+w, v+d)`, south `(u+2w+d, v+d)`.
- Ванильные модели рисуются с `scale(-1,-1,1)` — ось Y ВНИЗ («поднять» = минус).
- `RenderTypes.entityCutout(tex)` — без отсечения задних граней (`entityCutoutCull` — с ним); `RenderTypes.eyes(tex)` —
  полноярко, TRANSLUCENT (альфа тинта гасит свечение: `ARGB.color(a,255,255,255)`).
- Замерено: грань сущности в игре ≈ 0.45 от цвета текстуры — палитру текстур делать светлее (arrival).
- Невидимая сущность — `NoopRenderer` через `EntityRenderersEvent.RegisterRenderers`.
- Блок вне сетки в мире: `collector.submitMovingBlock(pose, MovingBlockRenderState, outline)`, начало — угол блока
  (`translate(-0.5,-0.5,-0.5)`), свет/биом класть руками. ⚠️ Работает ТОЛЬКО в мировом проходе — внутри модели
  предмета получается огромным и смещённым (slingshot).
- Блок-энтити: `dispatcher.getRenderer(be)`, `createRenderState()/extractRenderState(be, st, pt, cam, null)`, `dispatcher.submit(...)`.
- Доска таблички в 26.2 — МОДЕЛЬ БЛОКА в чанке, BER таблички рисует только текст; флаг — целиком BER.
  Прятать часть модели блока по данным блок-сущности: обёртка `DelegateBlockStateModel` в
  `ModelEvent.ModifyBakingResult` (`getBakingResult().blockStateModels().replaceAll`) + `level.getModelData(pos)`;
  ModelData ванильной BE — только миксином `getModelData()`. Перестройка секции при том же BlockState —
  `ClientLevel.setSectionDirtyWithNeighbors` (`setBlocksDirty` ничего не делает) (membraneplus).
- ⚠️ Спрятал модель СПЛОШНОГО блока (полка, основание кафедры) — у соседей остаются дыры (рентген): отсечение граней
  смотрит только на BlockState соседа. Лечение — миксин HEAD в приватный `ModelBlockRenderer.shouldRenderFace(BlockAndTintGetter,
  BlockPos, BlockState, Direction, BlockPos)` → `true`, если у соседа ModelData «спрятан» (membraneplus).
- Линза/контуры/призраки поверх мира без BER: собрать данные в `ClientTickEvent.Post`, камеру — в `ExtractLevelRenderStateEvent`
  (`getCamera().position()`), рисовать в `SubmitCustomGeometryEvent` (поза — относительно камеры);
  контур — `collector.submitShapeOutline(pose, shape, RenderTypes.lines(), argb, width, false)` (membraneplus).
- «Прицел сквозь»: клиентские миксины HEAD в `isPickable()` сущности и `BlockBehaviour.BlockStateBase.getShape(BlockGetter,
  BlockPos, CollisionContext)` (контекст луча — `EntityCollisionContext` с `LocalPlayer`). Сервер клик лучом не
  перепроверяет — только дистанцию, поэтому клик «сквозь» он принимает (membraneplus).
- Полупрозрачная модель блока в мире: `submitCustomGeometry(pose, RenderTypes.entityTranslucent(TextureAtlas.LOCATION_BLOCKS),
  (p, vc) -> vc.putBakedQuad(p, quad, quadInstance))`, `QuadInstance.setColor(argb)/setLightCoords` (membraneplus).
- Подмена ванильного BER — `registerBlockEntityRenderer` поверх (карта перезаписывается); свой state — подкласс ванильного
  (у `BlockEntityRenderState` нет setRenderData) (membraneplus).
- Текст-билборд: `submitText(pose, x, y, FormattedCharSequence, shadow, Font.DisplayMode, light, argb, bg, outline)`;
  поза translate → `mulPose(camera.orientation)` → `scale(s,-s,s)`. У `submitNameTag` int-параметр — СВЕТ, не цвет.
- Секции чанков/свой меш из блоков — liftoff/CLAUDE.md (UBO `ChunkSection`, `SectionCompiler`, `RenderLevelStageEvent.AfterOpaqueBlocks`).

## Слои игрока и состояние кадра
- `EntityRenderersEvent.AddLayers` → `for (PlayerModelType skin : event.getSkins())`, `event.getPlayerRenderer(skin)`;
  слой — `RenderLayer<AvatarRenderState, PlayerModel>`. На голову: `model.root().translateAndRotate(pose)` +
  `model.translateToHead(pose)` + ванильные `translate(0,-0.25,0)`, `YP 180`, `scale(0.625,-0.625,-0.625)` (slingshot).
- Свои данные в state: `RegisterRenderStateModifiersEvent#registerAvatarEntityModifier` + `ContextKey<T>`,
  читать `state.getRenderData(key)`.
- Прятать игроков: `RenderPlayerEvent.Pre<?>` + `AvatarRenderState.isSpectator`. Альфа тела — `getModelTint` +
  `entityTranslucentCullItemTarget` (soulbirth/essence).
- Скрыть ник: `RenderNameTagEvent.CanRender.setCanRender(TriState)`; `TriState` в .64 — `net.minecraft.util.TriState`.

## Модели предметов (items/*.json, 26.2)
- Какую модель рисовать, решает компонент `DataComponents.ITEM_MODEL` (по умолчанию = id предмета).
  ⚠️ НЕ подменять `assets/minecraft/items/*.json` — при нескольких модах побеждает последний (weaponskins).
- Свой тип item-модели: `RegisterItemModelsEvent#register(id, MapCodec)` в клиентском `@Mod`;
  `ItemModel#update(state, stack, resolver, context, level, ItemOwner owner, seed)`, живая сущность — `owner.asLivingEntity()`.
  Свой слой: `state.newLayer().setupSpecialModel(renderer, arg)` + `setItemTransform(transforms.getTransform(context))`.
  Блок внутри item-модели — как модель предмета: свой `ItemStackRenderState`, `resolver.updateForTopItem(..., ItemDisplayContext.NONE, ...)`.
- Анимированный слой: `setAnimated()`, иначе GUI-атлас закэширует один кадр (шаблоны).
- Особые модели (щит/трезубец в руке): `RegisterSpecialModelRendererEvent.register(id, MapCodec)`.
- Плоский предмет в 1-м лице под углом — это ваниль (`item/generated` firstperson rotation [0,-90,25]).
- Светящийся слой предмета: `ExtraFaceData(0xFFFFFFFF, 15, false)` в `ItemLayerKey` (шаблоны).
- Бейк-ошибки: `Unable to bake item model: '<id предмета>'` — грепать лог по этой фразе.

## Жидкости, атласы, палитры
- Текстуры жидкости — моделью: `RegisterFluidModelsEvent.register(new FluidModel.Unbaked(new Material(id), ...), still, flowing)`;
  туман — `IClientFluidTypeExtensions.modifyFogColor/modifyFogRender` (coredetonation).
- Палитры тримов: источник `neoforge:directory_paletted_permutations` сканирует `trims/items`, `trims/color_palettes`
  во всех неймспейсах; серый ключ ванили 224,192,160,128,96,64,32,0. Источники атласов из паков СКЛЕИВАЮТСЯ (шаблоны).
- Атлас частиц сканирует `textures/particle/` всех неймспейсов; спрайт — `AtlasManager.getAtlasOrThrow(AtlasIds.PARTICLES).getSprite(id)`.

## HUD и экраны (extract-модель)
- Слой HUD: `RegisterGuiLayersEvent#registerAbove(VanillaGuiLayers.CAMERA_OVERLAYS, id, layer)` / `registerAboveAll` / `registerBelow(HOTBAR)`.
  Рисование: `GuiGraphicsExtractor.fill(RenderPipelines.GUI, ...)` / `fill(x0,y0,x1,y1,argb)`,
  `blit(RenderPipelines.GUI_TEXTURED, tex, ..., ARGB.white(alpha))`, текст `graphics.text(font, ...)`, `guiWidth()/guiHeight()`.
- Поверх открытых экранов — `ScreenEvent.Render.Post#getGuiGraphics()`.
- Отмена чужих слоёв — `RenderGuiLayerEvent.Pre`; слои рендерятся и при F1. Если другой мод гасит ВСЕ слои на HIGHEST,
  свои возвращать обработчиком LOWEST с `receiveCanceled = true` (cutscenedirector ↔ cutscene).
- Экран: `extractRenderState/extractBackground(GuiGraphicsExtractor...)`, мышь `mouseClicked(MouseButtonEvent, boolean)`,
  клавиши `keyPressed(KeyEvent)`, символы `charTyped(CharacterEvent)`.
- Контейнер: `getLeftPos()/getTopPos()/getHoveredSlot()`; клик по слоту перехватывается
  `ScreenEvent.MouseButtonPressed.Pre` + `setCanceled(true)` — без миксина.
- Экран: `mc.gui.screen()` / `mc.gui.setScreen()`. Заголовок шире ~13 символов вылезает за 1280×720.
- Ванильные гизмо (линии/кубы/текст в мире): `Gizmos.line/arrow/cuboid/billboardText` из `ClientTickEvent.Post`, живут один тик.

## Камера, ввод, клавиши
- Позиции камеры события нет: миксин TAIL `Camera.alignWithEntity(float)` (до `prepareCullFrustum`); углы —
  `ViewportEvent.ComputeCameraAngles` (`setYaw/Pitch/Roll`, тряска), FOV — `ComputeFov`/`ComputeFovModifierEvent`.
  `detached=false` → своё тело не рисуется.
- Дрожь предмета в руке — `RenderHandEvent` (`getPoseStack().translate`).
- Блокировка ввода: миксины `MouseHandler.turnPlayer` HEAD cancel, `KeyboardInput.tick` TAIL (обнулить `keyPresses`/`moveVector`),
  `Minecraft.handleKeybinds` HEAD cancel + `KeyMapping.releaseAll()`; колесо — `InputEvent.MouseScrollingEvent`.
- Клавиша: `new KeyMapping(name, KeyConflictContext.IN_GAME, InputConstants.Type.KEYSYM.getOrCreate(key), category)`,
  категория `new KeyMapping.Category(id)` + `RegisterKeyMappingsEvent.registerCategory`, перевод `key.category.<ns>.<path>`.
  ⚠️ Бинды не срабатывают при ЛЮБОМ открытом экране, включая экран смерти.
- C2S: `ClientPacketDistributor.sendToServer`.

## Небо, погода, свет
- Небо/туман/свет — атрибуты окружения (`EnvironmentAttributes.SKY_COLOR/FOG_COLOR/CLOUD_COLOR/SKY_LIGHT_FACTOR`), хука нет;
  миксин RETURN в приватный `ClientLevel.addEnvironmentAttributeLayers(Builder)` + `addTimeBasedLayer(attr, (v, tick) -> ...)` (coredetonation).
- Погода общая на сервер: `MinecraftServer.setWeatherParameters(clear, rain, raining, thundering)`.
  `isThundering()` = `thunderLevel*rainLevel > 0.9`, после `/weather thunder` разгоняется ~100 тиков (balllightning).

## Частицы
- Свои с отрисовкой: `RegisterParticleProvidersEvent.registerSpecial`, группа `RegisterParticleGroupsEvent.register(ParticleRenderType, factory)`,
  пайплайны `RegisterRenderPipelinesEvent` (fxparticles; миксин в ParticleEngine не нужен).
- `ParticleType` абстрактный: свой подкласс с `codec()` (MapCodec) и `streamCodec()`; `/particle` парсит `{...}` через `type.codec().codec()`.
- Частица из JSON без зависимости: реестр `PARTICLE_TYPE` + `type.codec().codec().parse(RegistryOps(JsonOps), json)`.
- `ClientLevel.doAddParticle` с `getOverrideLimiter()==true` — без проверки 32 блоков.
- Замирание частиц — миксин `ParticleEngine.tick()` / `extract(...)` (coredetonation).
- Отправка: `ServerLevel.sendParticles(player, opts, overrideLimiter, alwaysShow, x,y,z, count, dx,dy,dz, speed)` —
  512 блоков при override, требует `player.level() == this`; count 0 = один «эффект».

## Звук
- Свои звуки в реестре НЕ обязательны: сервер шлёт `ClientboundSoundPacket(Holder.direct(SoundEvent.createVariableRangeEvent(id)), source, x,y,z, vol, pitch, seed)`,
  клиент резолвит по `sounds.json`. Громкость > 1 расширяет слышимость (≈ volume×16 блоков).
- «В ушах» на клиенте: `new SimpleSoundInstance(id, SoundSource.MASTER, vol, pitch, random, false, 0, Attenuation.NONE, 0,0,0, true)`;
  зацикленный — `AbstractTickableSoundInstance` (`stop()` protected final). Отмена — `PlaySoundEvent.setSound(null)`.
- Свой аудиопоток (файл из кэша, mp3, живое радио) без sounds.json и миксинов: наследник `AbstractSoundInstance`
  с синтетическим `resolve()` (`new WeighedSoundEvents(id, null)` + `this.sound = new Sound(id, ..., stream=true, ...)`)
  и переопределённым NeoForge-хуком `getStream(SoundBufferLibrary, Sound, boolean)` → свой `AudioStream`
  (PCM 16 бит LE). OGG — ванильный `JOrbisAudioStream`, MP3 — JLayer (jarJar). Дальность = volume×16 (vinyl).
- Пустой буфер из `AudioStream.read` = конец: OpenAL доигрывает очередь и канал останавливается. Живым потокам
  при недоборе отдавать тишину (vinyl `LiveHub`).
- Файл с диска игрока: `TinyFileDialogs.tinyfd_openFileDialog` (lwjgl-tinyfd в клиенте) — в отдельном потоке;
  перетаскивание в окно — `Screen.onFilesDrop(List<Path>)` (vinyl `SourcePicker`).
- Генерация своих OGG — numpy + soundfile (`tools/gen_sounds.py` в coredetonation/arrival), пик 0.7 (Vorbis перехлёстывает).

## Шейдеры / пост-эффекты
- Штатно: `post_effect` JSON + GLSL с UBO, `GameTime` из Globals, `GameRenderer.setPostEffect` — без миксинов (нарко).
- Аддитивный слой поверх модели — `RenderPipelines.ENERGY_SWIRL` (blend ONE/ONE); для носимой брони тип рендера обязан
  иметь `VIEW_OFFSET_Z_LAYERING`, иначе режется глубиной (шаблоны).
