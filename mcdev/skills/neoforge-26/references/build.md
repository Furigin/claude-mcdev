# Сборка: ModDevGradle, Java 25, Windows с кириллицей

## Связка версий (на 2026-09)
- MC 26.2, Java 25 (toolchain качает Gradle), ModDevGradle **2.0.141**, Gradle **9.6.1**.
- NeoForge: выверено на `26.2.0.8-beta`, `.64` и `.75`. Серверные моды держать ровно на версии NeoForge сервера.
  `-Pneo_version=...` перекрывает gradle.properties; для оффлайн-кэша чужих версий нужен `mavenCentral()` в repositories.
- Диапазоны в mods.toml открыты вверх: `versionRange="[${neo_version},)"`, `minecraft_version_range=[26.2,)`.

## Как собирать
- Инструмент `mc_build` (плагин mcdev) — сам берёт локальный дистрибутив нужной версии Gradle и `--offline`,
  возвращает ошибки javac без мусора. Вручную: `~/.gradle/wrapper/dists/gradle-9.6.1-bin/*/gradle-9.6.1/bin/gradle build --offline`
  (wrapper-дистрибутивы тут бывают битыми).
- Не гнать gradle через `| tail` — код возврата берётся у пайпа и маскирует падение.
- Быстрее, чем build: `compileJava`.
- Configuration cache включён в gradle.properties проектов; задачи, читающие JavaExec (dumpTestLaunch), — только с
  `--no-configuration-cache` или `notCompatibleWithConfigurationCache` (так сделан init-скрипт mcdev).

## Кодировки
- `tasks.withType(JavaCompile) { options.encoding = 'UTF-8' }`.
- Шаблон mods.toml с кириллицей: в `generateModMetadata` — `filteringCharset = 'UTF-8'`, иначе Groovy-шаблонизатор
  падает (системная кодировка Windows — cp1251).
- `gradle.properties` — ISO-8859-1: кириллица в значениях только `\uXXXX` (в комментариях можно).
- Файлы аргументов MDG (`build/moddev/*RunVmArgs.txt`) — в cp1251.

## Кириллица (не-ASCII) в путях проекта
- Glob-тул по кириллическим путям НЕ работает — Grep/Bash.
- JUnit: classpath тест-воркера ломается → копировать классы во временную ASCII-папку (`syncTestClassesAscii` в cutscene).

## mc-sources
- Декомпилированные исходники MC+NeoForge: `mc_sources` (mcdev) → `~/.mcdev/sources/<neo_version>/` + junction `mc-sources`
  (в .gitignore). Исторически много модов смотрят junction-ом на `гост/mc-sources`.
- Источники jar: `build/moddev/artifacts/minecraft-patched-<ver>-sources.jar` и
  `~/.gradle/caches/modules-2/files-2.1/net.neoforged/neoforge/<ver>/*/neoforge-<ver>-sources.jar`.
- Пересоздать junction вручную: `New-Item -ItemType Junction -Path mc-sources -Target "<цель>"`.

## Зависимости
- Мягкая зависимость на соседний мод: `libs/<mod>.jar` (не в git) + `compileOnly files(...)`, для dev — копия в `run/mods/`
  (или `mc_launch extra_mods`). Классы — только в `integration/*Compat`.
- jarJar: MDG пишет диапазон сам; с диапазоном версий в `--offline` не резолвится — фиксированная версия. В dev jar-in-jar
  НЕ распаковывается — положить мод в `run/mods` (шаблоны/Elytra Trims).
- Не-мод библиотека (JLayer и т.п.): `implementation` + `jarJar(...) { version { strictly '[x]' } }` и
  `tasks.named('jar', Jar) { from(tasks.named('jarJar')) }` — иначе в jar не попадёт. `additionalRuntimeClasspath`
  для 26.2 УДАЛЁН (ошибка конфигурации) — в dev хватает `implementation` (vinyl).
- Mixin: `<мод>.mixins.json` (`JAVA_25`), `[[mixins]]` в mods.toml; Mixin 0.17.3 и MixinExtras 0.5.4 уже в NeoForge.
  Mojang-имена в рантайме → refmap не нужен. Анонимные классы в миксинах нельзя — передавать лямбды.
- Access Transformer: `META-INF/accesstransformer.cfg` подхватывается автоматически.
- Dev-код (автотесты, зонды) — отдельный пакет, исключённый из jar, или отдельный sourceSet (гост `src/probe`).

## Лицензии чужих ассетов
- MIT/LGPL/CC0 — можно, текст лицензии класть в jar (`META-INF/licenses/...`), авторство в `credits` mods.toml.
- ARR/без лицензии — только приватная сборка, предупредить пользователя; исходники чужого — в .gitignore.
